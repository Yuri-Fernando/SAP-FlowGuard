import { useEffect, useState } from "react";
import { get, hasToken, type Me, post, setToken, useApi } from "./api";
import { at } from "./format";
import { Action, Block } from "./ui";
import { Executive } from "./views/Executive";
import { Incidents } from "./views/Incidents";
import { Integrations } from "./views/Integrations";
import { Orders } from "./views/Orders";
import { Overview } from "./views/Overview";
import { Quality } from "./views/Quality";

export type Filters = { period: string; dealer: string };
/** `scope` identifica pessoa + concessionária: quando muda, nenhum dado anterior continua na tela. */
export type ViewProps = { me: Me; filters: Filters; query: string; scope: string };

const VIEWS = {
  overview: ["Visão geral", Overview],
  orders: ["Pedidos", Orders],
  integrations: ["Integrações ERP", Integrations],
  incidents: ["Incidentes e causa raiz", Incidents],
  quality: ["Qualidade e entrega", Quality],
  executive: ["Executivo", Executive],
} as const;
type View = keyof typeof VIEWS;
const PERIODS = [["7d", "7 dias"], ["30d", "30 dias"], ["90d", "90 dias"]] as const;

const current = (): View => {
  const name = location.hash.slice(1);
  return name in VIEWS ? (name as View) : "overview";
};

function Login({ enter }: { enter: () => void }) {
  const [people, setPeople] = useState<{ subject: string; name: string }[] | null>(null);
  const [failure, setFailure] = useState(false);
  useEffect(() => {
    get<{ subject: string; name: string }[]>("/demo/personas").then(setPeople, () => setFailure(true));
  }, []);
  const login = async (subject: string) => {
    const { access_token } = await post<{ access_token: string }>("/demo/token", { subject });
    setToken(access_token);
  };
  return (
    <main className="login">
      <h1>FlowGuard DealerOps</h1>
      <p>Escolha uma identidade de demonstração. Cada uma vê só o que o papel dela permite.</p>
      {failure && (
        <div className="state error" role="alert">
          A API não respondeu ou a identidade de demonstração está desligada (<code>DEMO_AUTH</code>).
        </div>
      )}
      <div className="row">
        {people?.map((p) => (
          <Action key={p.subject} run={() => login(p.subject)} done={enter}>{p.name}</Action>
        ))}
      </div>
    </main>
  );
}

function Portal({ leave }: { leave: () => void }) {
  const me = useApi<Me>("/me", "session", 300_000);
  const [view, setView] = useState<View>(current);
  const [filters, setFilters] = useState<Filters>({ period: "30d", dealer: "" });
  useEffect(() => {
    const follow = () => setView(current());
    addEventListener("hashchange", follow);
    return () => removeEventListener("hashchange", follow);
  }, []);

  return (
    <Block of={me}>
      {(user) => {
        const [title, Screen] = VIEWS[view];
        const query = `period=${filters.period}${filters.dealer ? `&dealer_id=${filters.dealer}` : ""}`;
        return (
          <>
            <header className="top">
              <div>
                <h1>FlowGuard DealerOps</h1>
                <p>
                  Provedor SAP: <b>{user.sap_mode}</b>
                  {user.dataset && <> · seed {user.dataset.seed} · base ancorada em {at(user.dataset.anchor)}</>}
                </p>
              </div>
              <div className="row"><span>{user.subject}</span><button onClick={leave}>Sair</button></div>
            </header>
            <nav aria-label="Visões">
              {Object.entries(VIEWS).map(([key, [name]]) => (
                <a key={key} href={`#${key}`} aria-current={key === view ? "page" : undefined}>{name}</a>
              ))}
            </nav>
            <div className="filters">
              <label>
                Período
                <select value={filters.period} onChange={(e) => setFilters({ ...filters, period: e.target.value })}>
                  {PERIODS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                </select>
              </label>
              <label>
                Concessionária
                <select value={filters.dealer} onChange={(e) => setFilters({ ...filters, dealer: e.target.value })}>
                  {(user.all_dealers || user.dealers.length > 1) && <option value="">Todas as permitidas</option>}
                  {user.dealers.map((d) => <option key={d.id} value={d.id}>{d.code} · {d.region}</option>)}
                </select>
              </label>
            </div>
            <main aria-label={title}>
              <Screen me={user} filters={filters} query={query} scope={`${user.subject}|${filters.dealer}`} />
            </main>
          </>
        );
      }}
    </Block>
  );
}

export function App() {
  const [inside, setInside] = useState(hasToken);
  const leave = () => {
    setToken(null);
    setInside(false);
  };
  useEffect(() => {
    addEventListener("flowguard:signed-out", leave);
    return () => removeEventListener("flowguard:signed-out", leave);
  }, []);
  return (
    <>
      <div className="demo" role="note">Dados sintéticos — ambiente de demonstração</div>
      <div className="shell">{inside ? <Portal leave={leave} /> : <Login enter={() => setInside(true)} />}</div>
    </>
  );
}
