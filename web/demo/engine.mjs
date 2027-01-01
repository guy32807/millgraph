/** Millgraph in one page: its Python in Pyodide, its SQL in PGlite, and its graph in Oxigraph. The page's worker and the
 * test both start it from here. */
export async function createEngine({ python, PGlite, Store, files, migrations }) {
  const pg = new PGlite({ relaxedDurability: true });
  const ready = (async () => {
    for (const sql of migrations) await pg.exec(sql);
  })();
  python.registerJsModule("demo_host", {
    async sql(text, values) {
      await ready;
      const { rows, affectedRows, fields } = await pg.query(text, JSON.parse(values));
      return JSON.stringify({ rows, count: rows.length || affectedRows || 0, fields: fields.length > 0 });
    },
    graph: () => new Store(),
    ask: (store, sparql) => store.query(sparql, { use_default_graph_as_union: true, results_format: "json" }),
  });
  await python.loadPackage(["pydantic", "fastapi", "httpx"], { messageCallback: () => {} });
  const home = "/home/pyodide/demo";
  python.FS.mkdirTree(`${home}/millgraph`);
  for (const [name, text] of Object.entries(files)) python.FS.writeFile(`${home}/${name}`, text);
  const demo = python.runPython(`import sys\nsys.path.insert(0, "${home}")\nfrom start import demo\ndemo`);
  await demo.begin();
  return {
    pg,
    demo,
    ask: async (method, address, body = "", tell, number = 0) => JSON.parse(await demo.ask(method, address, body, tell, number)),
    leave: (number) => demo.leave(number),
    examples: () => demo.examples(),
  };
}
