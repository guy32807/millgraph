import { useState } from "react";
import { useSearchParams } from "react-router";
import { LineageMap } from "../LineageMap";

const TRY = ["L-4471", "L-4501", "L-4521", "PO-310"];

export function GraphPage() {
  const [params, setParams] = useSearchParams();
  const lot = params.get("lot") ?? "L-4471";
  const [text, setText] = useState(lot);
  const show = (id: string) => {
    setText(id);
    setParams({ lot: id });
  };
  return (
    <main>
      <h1>Follow a lot</h1>
      <p>From a bar of metal to an aircraft: every step that a fault can take, in one question to the graph.</p>
      <form
        className="search"
        onSubmit={(e) => {
          e.preventDefault();
          show(text.trim().toUpperCase());
        }}
      >
        <label>
          Lot or purchase order
          <input value={text} onChange={(e) => setText(e.target.value)} required maxLength={20} />
        </label>
        <button>Follow it</button>
      </form>
      <p>
        Try{" "}
        {TRY.map((id) => (
          <button key={id} className="link" onClick={() => show(id)}>
            {id}
          </button>
        ))}
      </p>
      <LineageMap lot={lot} />
    </main>
  );
}
