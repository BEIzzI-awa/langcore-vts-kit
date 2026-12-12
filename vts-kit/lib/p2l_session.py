"""Start a PSD2Live MCP process for one run and hand back a script client.

PSD2Live's temp files and home directory are redirected into the run's work folder. When a JDK is
on the machine its Java preferences are kept in memory too; without one PSD2Live uses its normal
preferences, as it does when a person opens it.
"""
import contextlib
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
from p2l_process import ProcessTree  # noqa: E402

LOCAL_PREFERENCES = '''
import java.util.HashMap;
import java.util.Map;
import java.util.prefs.AbstractPreferences;
import java.util.prefs.Preferences;
import java.util.prefs.PreferencesFactory;

public final class LocalPreferences implements PreferencesFactory {
    private final Node user = new Node(null, "");
    private final Node system = new Node(null, "");
    public Preferences userRoot() { return user; }
    public Preferences systemRoot() { return system; }
    private static final class Node extends AbstractPreferences {
        private final Map<String,String> values = new HashMap<>();
        private final Map<String,Node> children = new HashMap<>();
        Node(Node parent, String name) { super(parent, name); }
        protected void putSpi(String key,String value) { values.put(key,value); }
        protected String getSpi(String key) { return values.get(key); }
        protected void removeSpi(String key) { values.remove(key); }
        protected void removeNodeSpi() { ((Node)parent()).children.remove(name()); }
        protected String[] keysSpi() { return values.keySet().toArray(String[]::new); }
        protected String[] childrenNamesSpi() { return children.keySet().toArray(String[]::new); }
        protected AbstractPreferences childSpi(String name) {
            return children.computeIfAbsent(name, key -> new Node(this,key));
        }
        protected void syncSpi() {}
        protected void flushSpi() {}
    }
}
'''


@contextlib.contextmanager
def session(work: Path, tool: Path, profile: str = "full", timeout: float = 180):
    """tool: the folder that holds PSD2Live.exe."""
    work, tool = Path(work).resolve(), Path(tool).resolve()
    work.mkdir(parents=True, exist_ok=True)
    resources = str(tool / "app" / "resources")
    if resources not in sys.path:
        sys.path.insert(0, resources)
    from mcp_proxy import Client  # PSD2Live's own client

    env = os.environ.copy()
    for key in ("TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
                "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "JNA_TMPDIR"):
        d = work / key
        d.mkdir(exist_ok=True)
        env[key] = str(d)
    for key in ("JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "JAVA_TOOL_OPTIONS", "CLASSPATH"):
        env.pop(key, None)

    opts = [f'-Duser.home={work / "HOME"}', f'-Djava.io.tmpdir={work / "TEMP"}', f'-Djna.tmpdir={work / "TEMP"}',
            "-XX:-UsePerfData", f"-XX:ErrorFile={work}/hs_err_pid%p.log"]
    javac = shutil.which("javac")
    if javac:
        classes = work / "classes"
        classes.mkdir(exist_ok=True)
        source = work / "LocalPreferences.java"
        source.write_text(LOCAL_PREFERENCES, encoding="utf-8")
        done = subprocess.run([javac, "--release", "17", "-d", str(classes), str(source)], cwd=work, capture_output=True)
        if done.returncode == 0:
            opts += [f"-Xbootclasspath/a:{classes}", "-Djava.util.prefs.PreferencesFactory=LocalPreferences"]
    env["JAVA_TOOL_OPTIONS"] = " ".join(f'"{o}"' for o in opts)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_hex(24)

    # Python 3.13+ tempfile gives 0700 directories a private Windows ACL.
    # Use a unique directory under this run's already isolated work directory
    # so both the sandboxed launcher and PSD2Live inherit its access.
    store = work / f"store-{secrets.token_hex(16)}"
    store.mkdir()
    try:
        tree = ProcessTree([str(tool / "PSD2Live.exe"), "mcp", "--port", str(port), "--token", token,
                            "--store", str(store), "--profile", profile], cwd=work, env=env)
        client = None
        try:
            for _ in range(150):
                try:
                    conn = Client(endpoint=f"http://127.0.0.1:{port}/mcp", token=token, timeout=timeout)
                    conn.call("workspace_overview", {"limit": 1})
                    client = conn
                    break
                except Exception:
                    if tree.proc.poll() is not None:
                        raise RuntimeError("PSD2Live exited while starting; see hs_err_pid*.log in " + str(work))
                    time.sleep(0.4)
            if client is None:
                raise RuntimeError("PSD2Live did not answer within a minute")
            yield client
        finally:
            if client is not None:
                with contextlib.suppress(Exception):
                    client.close()
            tree.stop()
    finally:
        shutil.rmtree(store, ignore_errors=True)
