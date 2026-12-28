import { type ReactNode, useEffect, useRef, useState } from "react";
import { ApiError, type Loaded } from "./api";
import { label } from "./format";

const TONE: Record<string, [tone: string, icon: string]> = {
  CRITICAL: ["critical", "▲"], DEAD: ["critical", "▲"], FAIL: ["critical", "▲"], FAILED: ["critical", "▲"],
  open: ["critical", "▲"], HIGH: ["serious", "◆"], BACKORDER: ["serious", "◆"], UNKNOWN: ["serious", "◆"],
  MEDIUM: ["warning", "●"], RETRY: ["warning", "●"], OPEN: ["warning", "●"], "half-open": ["warning", "●"],
  SUCCEEDED: ["good", "✓"], DELIVERED: ["good", "✓"], RESOLVED: ["good", "✓"], PASS: ["good", "✓"],
  EXECUTED: ["good", "✓"], APPROVED: ["good", "✓"], closed: ["good", "✓"],
};

export function Badge({ code, text }: { code: string; text?: string }) {
  const [tone, icon] = TONE[code] ?? ["neutral", "○"];
  return <span className={`badge ${tone}`}><i aria-hidden>{icon}</i>{text ?? label(code)}</span>;
}

export function Card(props: { title: string; hint?: string; actions?: ReactNode; wide?: boolean; children: ReactNode }) {
  return (
    <section className={`card ${props.wide ? "wide" : ""}`}>
      <header>
        <div><h2>{props.title}</h2>{props.hint && <p>{props.hint}</p>}</div>
        {props.actions}
      </header>
      {props.children}
    </section>
  );
}

export function Tile({ name, value, note }: { name: string; value: string; note?: string }) {
  return <div className="tile"><span>{name}</span><strong>{value}</strong>{note && <small>{note}</small>}</div>;
}

const reason = (e: ApiError) =>
  e.status === 0 ? "A API não respondeu. Nova tentativa em até 30 segundos."
  : e.status === 403 ? "Seu papel não permite ver isto."
  : e.status === 429 ? "Muitas requisições. Aguarde um minuto."
  : e.message;

/** Os quatro estados de qualquer bloco: carregando, erro, vazio e conteúdo (que pode estar velho). */
export function Block<T>(props: {
  of: Loaded<T>;
  empty?: (data: T) => boolean;
  nothing?: string;
  children: (data: T) => ReactNode;
}) {
  const { data, error, loading, stale, fetchedAt, reload } = props.of;
  if (data === null) {
    if (error)
      return (
        <div className="state error" role="alert">
          <strong>Não foi possível carregar</strong>
          <span>{reason(error)}</span>
          {error.requestId && <code>requisição {error.requestId}</code>}
          <button onClick={reload}>Tentar de novo</button>
        </div>
      );
    return <div className="state" role="status">Carregando…</div>;
  }
  return (
    <div className={loading ? "refreshing" : undefined}>
      {stale && (
        <p className="stale" role="alert">
          Dados de {fetchedAt?.toLocaleTimeString("pt-BR")}. A última atualização falhou: {error && reason(error)}
        </p>
      )}
      {props.empty?.(data) ? (
        <div className="state">{props.nothing ?? "Nada neste recorte."}</div>
      ) : (
        props.children(data)
      )}
    </div>
  );
}

export function Drawer({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => ref.current?.showModal(), []);
  return (
    <dialog ref={ref} className="drawer" aria-label={title} onClose={close}
      onClick={(e) => e.target === ref.current && ref.current?.close()}>
      <div className="drawer-body">
        <header><h2>{title}</h2><button onClick={() => ref.current?.close()}>Fechar</button></header>
        {children}
      </div>
    </dialog>
  );
}

/** Botão que executa uma ação, trava enquanto ela corre e mostra o erro que a API devolveu. */
export function Action(props: { run: () => Promise<unknown>; done?: () => void; disabled?: boolean; kind?: string; children: ReactNode }) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const click = async () => {
    setBusy(true);
    setFailure(null);
    try {
      await props.run();
      props.done?.();
    } catch (error) {
      setFailure(error instanceof ApiError ? reason(error) : "Falha inesperada");
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <button className={props.kind} onClick={() => void click()} disabled={busy || props.disabled}>
        {busy ? "Enviando…" : props.children}
      </button>
      {failure && <span className="failure" role="alert">{failure}</span>}
    </>
  );
}

export function Timeline({ events }: { events: { at: string; event: string; actor: string; notes?: string }[] }) {
  return (
    <ol className="timeline">
      {events.map((e, i) => (
        <li key={i}>
          <time>{new Date(e.at).toLocaleString("pt-BR")}</time>
          <b>{e.event}</b> <span>{e.actor}</span>
          {e.notes && <p>{e.notes}</p>}
        </li>
      ))}
    </ol>
  );
}
