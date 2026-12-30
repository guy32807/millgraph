import { type Lineage, useLineage } from "./api";
import { Problem } from "./ui";
import { place } from "./words";

const W = 168;
const H = 56;
const GAP_X = 56;
const GAP_Y = 14;

export function LineageMap({ lot }: { lot: string }) {
  const found = useLineage(lot);
  if (found.error) return <Problem error={found.error} />;
  if (!found.data) return <p className="dim">Loading…</p>;
  return <Drawing data={found.data} />;
}

function Drawing({ data }: { data: Lineage }) {
  const things = place(data);
  const at = new Map(things.map((t) => [t.id, { x: t.column * (W + GAP_X), y: t.row * (H + GAP_Y) }]));
  const width = Math.max(...things.map((t) => t.column)) * (W + GAP_X) + W + 4;
  const height = Math.max(...things.map((t) => t.row)) * (H + GAP_Y) + H + 4;
  const shipped = data.orders.filter((o) => o.state === "shipped").map((o) => o.id);
  const count = (n: number, thing: string) => `${n} ${thing}${n === 1 ? "" : "s"}`;
  return (
    <>
      <p className="dim">
        {data.start} reaches {count(data.work_orders.length, "work order")} and {count(data.orders.length, "customer order")}.
        {shipped.length > 0 && ` Already shipped: ${shipped.join(", ")}.`}
      </p>
      <div className="map" tabIndex={0} role="region" aria-label={`Map of what ${data.start} reaches`}>
        <svg
          width={width}
          height={height}
          viewBox={`-2 -2 ${width} ${height}`}
          role="img"
          aria-label={data.links.map(([a, b]) => `${a} leads to ${b}`).join(". ")}
        >
          {data.links.map(([from, to]) => {
            const a = at.get(from);
            const b = at.get(to);
            if (!a || !b) return null;
            const [x1, y1, x2, y2] = [a.x + W, a.y + H / 2, b.x, b.y + H / 2];
            const bend = GAP_X / 2;
            return <path key={`${from}-${to}`} d={`M${x1} ${y1}C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`} />;
          })}
          {things.map((t) => {
            const { x, y } = at.get(t.id)!;
            const alarm = t.state === "shipped" || t.state === "on hold";
            const looks = `thing${t.id === data.start ? " start" : ""}${alarm ? " alarm" : ""}`;
            return (
              <g key={t.id} className={looks} transform={`translate(${x} ${y})`}>
                <rect width={W} height={H} rx={t.kind === "work" ? 0 : 12} />
                <text x={12} y={23} className="name">
                  {t.id}
                  {t.state && `, ${t.state}`}
                </text>
                <text x={12} y={43}>
                  {t.note}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
      <p className="legend dim">
        <span className="key round" /> lot or customer order <span className="key" /> work order{" "}
        <span className="key round red" /> on hold or shipped
      </p>
    </>
  );
}
