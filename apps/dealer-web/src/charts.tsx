import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import { ticks } from "./format";

const HEIGHT = 200;
const PAD = { top: 12, right: 14, bottom: 24, left: 46 };

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([entry]) => entry && setWidth(entry.contentRect.width));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return { ref, width: Math.max(width, 260) };
}

export type Series = { name: string; slot: 1 | 2 | 3; values: (number | null)[] };

/** Linhas sobre um único eixo. Ponteiro ou setas movem o cursor, e a dica mostra todas as séries. */
export function LineChart(props: {
  title: string;
  labels: string[];
  series: Series[];
  format: (value: number | null) => string;
  axis?: (value: number) => string;
}) {
  const { title, labels, series, format, axis = (v) => String(v) } = props;
  const { ref, width } = useWidth();
  const [active, setActive] = useState<number | null>(null);
  const known = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const scale = ticks(Math.max(0, ...known));
  const top = scale.at(-1) ?? 1;
  const plot = { w: width - PAD.left - PAD.right, h: HEIGHT - PAD.top - PAD.bottom };
  const x = (i: number) => PAD.left + (labels.length > 1 ? (i / (labels.length - 1)) * plot.w : plot.w / 2);
  const y = (v: number) => PAD.top + plot.h - (v / top) * plot.h;
  const every = Math.max(1, Math.ceil(labels.length / Math.max(2, Math.floor(plot.w / 64))));

  /** Um valor ausente interrompe a linha: ligar os vizinhos inventaria a medida. */
  const path = (values: Series["values"]) =>
    values
      .map((v, i) => (v === null ? "" : `${values[i - 1] == null ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`))
      .join("");
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const at = Math.round(((event.clientX - box.left - PAD.left) / plot.w) * (labels.length - 1));
    setActive(Math.min(labels.length - 1, Math.max(0, at)));
  };
  const keys = (event: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    setActive((i) => Math.min(labels.length - 1, Math.max(0, (i ?? -step) + step)));
  };

  return (
    <figure className="chart" ref={ref}>
      {series.length > 1 && (
        <figcaption className="legend">
          {series.map((s) => (
            <span key={s.name}><i className={`line-key s${s.slot}`} />{s.name}</span>
          ))}
        </figcaption>
      )}
      <div className="plot">
        <svg
          width={width} height={HEIGHT} role="img" tabIndex={0}
          aria-label={`${title}. Use as setas para percorrer; os valores também estão na tabela.`}
          onPointerMove={move} onPointerLeave={() => setActive(null)}
          onKeyDown={keys} onBlur={() => setActive(null)}
        >
          {scale.map((t) => (
            <g key={t}>
              <line className={t === 0 ? "baseline" : "grid"} x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} />
              <text x={PAD.left - 8} y={y(t) + 4} textAnchor="end">{axis(t)}</text>
            </g>
          ))}
          {labels.map((name, i) =>
            i % every === 0 ? (
              <text key={name + i} x={x(i)} y={HEIGHT - 6} textAnchor="middle">{name}</text>
            ) : null,
          )}
          {active !== null && <line className="crosshair" x1={x(active)} x2={x(active)} y1={PAD.top} y2={y(0)} />}
          {series.map((s) => <path key={s.name} className={`line s${s.slot}`} d={path(s.values)} />)}
          {active !== null &&
            series.map((s) => {
              const v = s.values[active];
              return v == null ? null : <circle key={s.name} className={`dot s${s.slot}`} cx={x(active)} cy={y(v)} r={5} />;
            })}
        </svg>
        {active !== null && (
          <div className={`tip ${x(active) > width / 2 ? "left" : ""}`} style={{ left: x(active) }} role="status">
            <small>{labels[active]}</small>
            {series.map((s) => (
              <span key={s.name}>
                <i className={`line-key s${s.slot}`} />
                <b>{format(s.values[active] ?? null)}</b> {s.name}
              </span>
            ))}
          </div>
        )}
      </div>
      <details>
        <summary>Ver como tabela</summary>
        <div className="scroll short">
          <table>
            <caption className="hidden">{title}</caption>
            <thead><tr><th>Período</th>{series.map((s) => <th key={s.name} className="num">{s.name}</th>)}</tr></thead>
            <tbody>
              {labels.map((name, i) => (
                <tr key={name + i}>
                  <td>{name}</td>
                  {series.map((s) => <td key={s.name} className="num">{format(s.values[i] ?? null)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

export type Bar = { name: string; value: number; shown: string; note?: string };

/** Barras horizontais de uma série. Nome e valor ficam escritos, então a cor não carrega nada. */
export function Bars({ title, bars }: { title: string; bars: Bar[] }) {
  const top = Math.max(...bars.map((b) => b.value), 0) || 1;
  return (
    <ul className="bars" aria-label={title}>
      {bars.map((b) => (
        <li key={b.name} tabIndex={b.note ? 0 : undefined}>
          <span className="bar-name">{b.name}</span>
          <span className="bar-track">
            <i style={{ width: `${(b.value / top) * 100}%` }} />
            <b>{b.shown}</b>
          </span>
          {b.note && <span className="bar-tip" role="tooltip">{b.note}</span>}
        </li>
      ))}
    </ul>
  );
}
