import { useCallback, useEffect, useRef, useState } from "react";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly requestId: string | null,
  ) {
    super(message);
  }
}

let token = sessionStorage.getItem("flowguard.token");
export const setToken = (value: string | null) => {
  token = value;
  if (value) sessionStorage.setItem("flowguard.token", value);
  else sessionStorage.removeItem("flowguard.token");
};
export const hasToken = () => token !== null;

export async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...init,
      headers: {
        ...(token ? { authorization: `Bearer ${token}` } : {}),
        ...(init.body ? { "content-type": "application/json" } : {}),
        ...(init.headers as Record<string, string> | undefined),
      },
    });
  } catch {
    throw new ApiError(0, "A API não respondeu", null);
  }
  if (response.ok) return response;
  const problem = await response.json().catch(() => null);
  if (response.status === 401) window.dispatchEvent(new Event("flowguard:signed-out"));
  throw new ApiError(
    response.status,
    problem?.detail ?? `Erro ${response.status}`,
    problem?.request_id ?? response.headers.get("x-request-id"),
  );
}

export const get = async <T>(path: string): Promise<T> => (await send(path)).json();

/** Quem chama guarda a chave entre tentativas: repetir a mesma ação não repete o efeito. */
export const post = async <T>(path: string, body?: unknown, key?: string): Promise<T> =>
  (
    await send(path, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
      headers: key ? { "idempotency-key": key } : undefined,
    })
  ).json();

export type Loaded<T> = {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  /** Há dados na tela, mas a última tentativa de atualizar falhou. */
  stale: boolean;
  fetchedAt: Date | null;
  reload: () => void;
};

type State<T> = Omit<Loaded<T>, "reload"> & { scope: string };
const blank = <T>(scope: string): State<T> => ({
  data: null, error: null, loading: true, stale: false, fetchedAt: null, scope,
});

/**
 * Busca, repete a cada `every` ms e descarta resposta atrasada de um filtro anterior.
 * Ao trocar `scope` (pessoa ou concessionária) a tela é limpa: nada do escopo anterior fica visível.
 */
export function useApi<T>(path: string | null, scope: string, every = 30_000): Loaded<T> {
  const [state, setState] = useState<State<T>>(() => blank(scope));
  const turn = useRef(0);

  const load = useCallback(async () => {
    if (path === null) return;
    const mine = ++turn.current;
    setState((s) => (s.scope === scope ? { ...s, loading: true } : blank(scope)));
    try {
      const data = await get<T>(path);
      if (mine === turn.current)
        setState({ data, error: null, loading: false, stale: false, fetchedAt: new Date(), scope });
    } catch (error) {
      if (mine === turn.current)
        setState((s) => ({
          ...s, error: error as ApiError, loading: false, stale: s.data !== null,
        }));
    }
  }, [path, scope]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), every);
    return () => {
      clearInterval(timer);
      turn.current++;
    };
  }, [load, every]);

  return { ...(state.scope === scope ? state : blank<T>(scope)), reload: load };
}

export type Dealer = { id: string; code: string; name: string; region: string };
export type Me = {
  subject: string;
  all_dealers: boolean;
  permissions: string[];
  dealers: Dealer[];
  sap_mode: string;
  dataset: { seed: number; anchor: string } | null;
};
export type Page<T> = { items: T[]; next_cursor: string | null };
export type Stamped<T> = { data: T; as_of: string };
export type OrderRow = {
  id: string;
  dealer_id: string;
  dealer_code: string;
  external_reference: string;
  status: string;
  currency: string;
  total: string;
  origin: string;
  sap_document: string | null;
  requested_at: string;
};
export type Job = {
  id: string;
  order_id: string;
  dealer_id: string;
  operation: string;
  status: string;
  attempts: number;
  last_error_code: string | null;
  last_error: string | null;
  correlation_id: string;
  created_at: string;
  finished_at: string | null;
  synthetic: boolean;
};
export type Exc = {
  exception_id: string;
  rule_id: string;
  status: string;
  severity: string;
  amount_at_risk: string;
  document: string[];
  evidence: { detail?: string };
  recommended_action: string;
};
export type Order = OrderRow & {
  revision: number;
  items: {
    sku: string;
    name: string;
    qty: number;
    qty_reserved: number;
    unit_price: string;
    line_total: string;
  }[];
  exceptions: Exc[];
  jobs: Job[];
};
export type TimelineEvent = { at: string; actor: string; event: string; notes?: string };
export type Incident = {
  id: string;
  dealer_id: string | null;
  source: string;
  title: string;
  severity: string;
  status: string;
  occurrences: number;
  opened_at: string;
  last_seen_at: string;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  resolved_at: string | null;
  root_cause_code: string | null;
  root_cause: string | null;
  prevention: string | null;
  runbook: string;
  timeline?: TimelineEvent[];
};
export type Queue = {
  integration_backlog: number;
  backlog_age_seconds: number | null;
  dead_letters: number;
  last_seeded_sync: string | null;
  last_live_sync: string | null;
};
export type Overview = Queue & {
  from: string;
  to: string;
  order_count: number;
  gross_total: number;
  open_orders: number;
  backorders: number;
  billed_orders: number;
  eligible_orders: number;
  orders_with_exception: number;
  exception_rate: number | null;
  deliveries_completed: number;
  on_time_delivery: number | null;
  lead_time_days: number | null;
  open_exceptions: number;
  amount_at_risk: number;
  open_incidents: number;
  resolved_incidents: number;
  mttr_minutes: number | null;
  mtta_minutes: number | null;
};
export type Health = {
  mode: string;
  write_target: string;
  circuit: string;
  workers: { alive: number };
  capabilities: Record<string, boolean | string | object>;
  traffic: {
    window_minutes: number;
    calls: number;
    failed_calls: number;
    has_synthetic: boolean;
    last_call_at: string | null;
    p50_ms: number | null;
    p95_ms: number | null;
    p99_ms: number | null;
    availability: number | null;
    codes: { status: string; calls: number }[];
    series: { bucket: string; at: string; calls: number; failed: number; p95_ms: number | null }[];
  };
  queue: Queue;
};
export type Errors = {
  exceptions: { rule_id: string; open: number; orders: number; action: string; amount_at_risk: number }[];
  root_causes: { code: string; incidents: number; mttr_minutes: number | null }[];
  severities: { severity: string; status: string; incidents: number }[];
};
export type DealerRow = {
  dealer_id: string;
  code: string;
  name: string;
  region: string;
  orders: number;
  gross_total: number;
  on_time_delivery: number | null;
  amount_at_risk: number;
};
export type Approval = {
  approval_id: string;
  action: string;
  resource_id: string | null;
  requested_by: string;
  requested_at: string;
  state: string;
  decided_by: string | null;
  expires_at: string | null;
};
export type Quality = {
  status: string;
  commit?: string;
  generated_at?: string;
  coverage?: { lines_percent: number; scope: string };
  suites: { name: string; status: string; tests: number; failures: number; seconds: number; command: string }[];
};
