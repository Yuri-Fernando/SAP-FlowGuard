import type { ViewProps } from "../App";
import { type Quality as Report, useApi } from "../api";
import { at, count, duration } from "../format";
import { Badge, Block, Card, Tile } from "../ui";

export function Quality({ scope }: ViewProps) {
  const report = useApi<Report>("/dashboard/quality", scope);
  return (
    <Block of={report}>
      {(r) => (
        <>
          <div className="tiles">
            <Tile name="Resultado" value={r.status === "PASS" ? "Aprovado" : r.status === "FAIL" ? "Reprovado" : "Não executado"} note={r.generated_at ? `medido em ${at(r.generated_at)}` : "nenhum relatório gravado"} />
            <Tile name="Commit medido" value={r.commit?.slice(0, 7) ?? "sem dados"} />
            <Tile name="Cobertura de linhas" value={r.coverage ? `${r.coverage.lines_percent.toLocaleString("pt-BR")}%` : "sem dados"} note={r.coverage?.scope} />
            <Tile name="Testes" value={count(r.suites.reduce((n, s) => n + s.tests, 0))} note={`${count(r.suites.reduce((n, s) => n + s.failures, 0))} falhas`} />
          </div>
          <Card title="Suítes" hint="Gravado por scripts/quality_report.py. O que não rodou aparece como não executado.">
            {r.suites.length === 0 ? <div className="state">Rode scripts/quality_report.py para gerar o relatório.</div> : (
              <div className="scroll">
                <table>
                  <thead><tr><th>Suíte</th><th>Resultado</th><th className="num">Testes</th><th className="num">Falhas</th><th className="num">Duração</th><th>Comando</th></tr></thead>
                  <tbody>{r.suites.map((s) => (
                    <tr key={s.name}><td>{s.name}</td><td><Badge code={s.status} /></td><td className="num">{count(s.tests)}</td><td className="num">{count(s.failures)}</td><td className="num">{duration(s.seconds)}</td><td><code>{s.command}</code></td></tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </Block>
  );
}
