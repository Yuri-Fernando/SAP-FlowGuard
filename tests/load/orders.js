// Carga de referência. Limites definidos antes de medir: p95 < 500 ms e >= 99,5% de sucesso.
//   RATE_LIMIT_PER_MINUTE=100000 docker compose up -d --wait flowguard-api worker
//   docker run --rm -i --network sap-flowguard_default -v "$PWD:/w" -w /w grafana/k6:1.8.3 \
//     run -e API=http://flowguard-api:8000 tests/load/orders.js
import { check } from "k6";
import http from "k6/http";

const API = __ENV.API || "http://127.0.0.1:8000";
const steady = (rate, exec) => ({
  executor: "constant-arrival-rate", rate, timeUnit: "1s", duration: "40s", preAllocatedVUs: 20, maxVUs: 60, exec,
});

export const options = {
  scenarios: { list: steady(30, "list"), overview: steady(3, "overview"), write: steady(3, "write") },
  thresholds: {
    "http_req_duration{scenario:list}": ["p(95)<500"],
    "http_req_failed{scenario:list}": ["rate<0.005"],
    "http_req_duration{scenario:overview}": ["p(95)<1000"],
    "http_req_duration{scenario:write}": ["p(95)<1000"],
    "http_req_failed{scenario:write}": ["rate<0.005"],
    dropped_iterations: ["count<1"],
  },
};

export function setup() {
  const login = http.post(`${API}/api/v1/demo/token`, JSON.stringify({ subject: "admin" }), {
    headers: { "content-type": "application/json" },
  });
  const headers = { authorization: `Bearer ${login.json("access_token")}`, "content-type": "application/json" };
  const dealer = http.get(`${API}/api/v1/me`, { headers }).json("dealers.0.id");
  const customer = http.get(`${API}/api/v1/customers?dealer_id=${dealer}`, { headers }).json("0.id");
  const product = http.get(`${API}/api/v1/stock?dealer_id=${dealer}&limit=100`, { headers }).json().find((p) => p.active);
  return { headers, dealer, customer, sku: product.sku, price: product.price };
}

export function list({ headers }) {
  const states = ["", "&status=DELIVERED", "&status=VALIDATED"];
  const reply = http.get(`${API}/api/v1/orders?limit=25${states[__ITER % 3]}`, { headers, tags: { name: "GET /orders" } });
  check(reply, { "lista 200": (r) => r.status === 200 });
}

export function overview({ headers }) {
  http.get(`${API}/api/v1/dashboard/overview?period=30d`, { headers, tags: { name: "GET /dashboard/overview" } });
}

export function write({ headers, dealer, customer, sku, price }) {
  const id = `${__VU}-${__ITER}-${Date.now()}`;
  const created = http.post(
    `${API}/api/v1/orders`,
    JSON.stringify({
      dealer_id: dealer, customer_id: customer, external_reference: `K6-${id}`, currency: "BRL",
      declared_total: price, items: [{ sku, qty: 1 }],
    }),
    { headers: { ...headers, "idempotency-key": `k6-create-${id}` }, tags: { name: "POST /orders" } },
  );
  if (!check(created, { "criado 201": (r) => r.status === 201 })) return;
  const confirmed = http.post(`${API}/api/v1/orders/${created.json("id")}/confirm`, null, {
    headers: { ...headers, "idempotency-key": `k6-confirm-${id}` }, tags: { name: "POST /orders/{id}/confirm" },
  });
  check(confirmed, { "confirmado 200": (r) => r.status === 200 });
}

export function handleSummary(data) {
  const of = (metric, scenario) => data.metrics[`${metric}{scenario:${scenario}}`]?.values ?? {};
  const round = (v) => (v === undefined ? null : Math.round(v * 10) / 10);
  const failed = Object.entries(data.metrics).flatMap(([name, m]) =>
    Object.entries(m.thresholds ?? {}).filter(([, t]) => !t.ok).map(([rule]) => `${name}: ${rule}`),
  );
  const report = {
    generated_at: new Date().toISOString(),
    commit: __ENV.COMMIT || null,
    environment: __ENV.ENVIRONMENT_NOTE || "docker compose local, SAP simulado, dados sintéticos",
    status: failed.length ? "FAIL" : "PASS",
    failed_thresholds: failed,
    requests: data.metrics.http_reqs.values.count,
    requests_per_second: round(data.metrics.http_reqs.values.rate),
    dropped_iterations: data.metrics.dropped_iterations?.values.count ?? 0,
    scenarios: ["list", "overview", "write"].map((name) => ({
      name,
      median_ms: round(of("http_req_duration", name).med),
      p95_ms: round(of("http_req_duration", name)["p(95)"]),
      max_ms: round(of("http_req_duration", name).max),
      failed_rate: of("http_req_failed", name).rate ?? null,
    })),
  };
  const body = `${JSON.stringify(report, null, 2)}\n`;
  // O resumo cru, no formato nativo do k6, é o que o QualityFabric importa.
  const raw = JSON.stringify({ commit: report.commit, metrics: data.metrics });
  return { stdout: body, "docs/evidence/load.json": body, "artifacts/k6-summary.json": raw };
}
