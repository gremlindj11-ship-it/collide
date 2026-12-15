// COLLIDE Web: Python runs here, off the page's main thread. Nothing in this worker talks to the network
// except loading Pyodide itself and the app's own py.zip.
importScripts("https://cdn.jsdelivr.net/pyodide/v0.28.3/full/pyodide.js");
let py = null, brain = null;
const ready = (async () => {
  py = await loadPyodide();
  await py.loadPackage("numpy");
  const buf = await (await fetch("py.zip")).arrayBuffer();
  py.unpackArchive(buf, "zip", {extractDir: "/app"});
  py.runPython("import sys; sys.path.insert(0, '/app'); from collide import webcore");
})();
const J = x => JSON.parse(py.runPython(`import json; json.dumps(${x})`));
onmessage = async e => {
  const {id, cmd, args} = e.data;
  try {
    await ready;
    let out;
    if (cmd === "ping") {
      out = true;
    } else if (cmd === "load") {
      py.globals.set("_xml", args.xml);
      py.runPython("_data = webcore.parse_rekordbox_xml(_xml); brain = webcore.Brain(_data); del _xml");
      if (args.saved) { py.globals.set("_saved", py.toPy(args.saved)); py.runPython("brain.load_rhythms(_saved); del _saved"); }
      out = J("{'tracks': _data['tracks'], 'playlists': _data['playlists'], 'listened': {str(k): v for k, v in brain.rh.items()}}");
    } else if (cmd === "listen") {
      py.globals.set("_pcm", args.pcm);
      out = J(`brain.listen(${args.n | 0}, _pcm.to_py(), ${args.sr | 0})`);
      out.full = J(`brain.rhythm_of(${args.n | 0})`);
      py.runPython("del _pcm");
    } else if (cmd === "next") {
      if (!["flow", "lift", "twist", "reset"].includes(args.intent) || !["off", "spotter", "copilot", "explorer"].includes(args.level)) throw new Error("bad request");
      out = J(`brain.next(${args.n | 0}, ${JSON.stringify(args.intent)}, ${JSON.stringify(args.level)})`);
    } else if (cmd === "transition") {
      out = J(`brain.transition(${args.a | 0}, ${args.b | 0})`);
    } else if (cmd === "surprise") {
      out = J(`brain.surprise(${args.n | 0})`);
    } else throw new Error("unknown command");
    postMessage({id, result: out});
  } catch (err) { postMessage({id, error: String(err && err.message || err).slice(-400)}); }
};
