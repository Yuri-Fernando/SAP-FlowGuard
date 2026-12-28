const number = new Intl.NumberFormat("pt-BR");
const compact = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
const brl = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const percent = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });
const dateTime = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
});

/** Ausência de dado é "sem dados", nunca zero: 0% de entregas no prazo é outra afirmação. */
export const EMPTY = "sem dados";
type Maybe = number | string | null | undefined;

const orEmpty = (value: Maybe, show: (n: number) => string): string =>
  value === null || value === undefined || value === "" ? EMPTY : show(Number(value));

export const count = (v: Maybe) => orEmpty(v, (n) => number.format(n));
export const short = (v: Maybe) =>
  orEmpty(v, (n) => (n < 10_000 ? number.format(n) : compact.format(n)));
export const money = (v: Maybe) => orEmpty(v, (n) => brl.format(n));
export const shortMoney = (v: Maybe) => orEmpty(v, (n) => `R$ ${compact.format(n)}`);
export const pct = (v: Maybe) => orEmpty(v, (n) => percent.format(n));
export const ms = (v: Maybe) => orEmpty(v, (n) => `${number.format(Math.round(n))} ms`);
export const at = (iso: string | null | undefined) => (iso ? dateTime.format(new Date(iso)) : "–");
export const day = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;

export function duration(seconds: Maybe): string {
  return orEmpty(seconds, (s) => {
    if (s < 60) return `${Math.round(s)} s`;
    if (s < 3600) return `${Math.round(s / 60)} min`;
    if (s < 172_800) return `${number.format(Math.round(s / 360) / 10)} h`;
    return `${number.format(Math.round(s / 8640) / 10)} dias`;
  });
}

/** Escala de eixo com passos 1, 2 ou 5: o topo cobre o maior valor. */
export function ticks(max: number, steps = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / steps;
  const base = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * base).find((s) => s >= raw) ?? raw;
  const top = Math.ceil(max / step);
  return Array.from({ length: top + 1 }, (_, i) => Number((i * step).toPrecision(12)));
}

const LABELS: Record<string, string> = {
  DRAFT: "Rascunho", VALIDATED: "Validado", CONFIRMED: "Confirmado", BACKORDER: "Sem estoque",
  ALLOCATED: "Alocado", SHIPPED: "Em entrega", DELIVERED: "Entregue", CANCELLED: "Cancelado",
  PENDING: "Pendente", IN_PROGRESS: "Em execução", RETRY: "Nova tentativa",
  UNKNOWN: "Resultado incerto", SUCCEEDED: "Concluído", DEAD: "Fila morta (DLQ)", OPEN: "Aberto",
  ACKNOWLEDGED: "Reconhecido", RESOLVED: "Resolvido", CRITICAL: "Crítica", HIGH: "Alta",
  MEDIUM: "Média", LOW: "Baixa", APPROVED: "Aprovada", REJECTED: "Recusada", EXPIRED: "Expirada",
  EXECUTED: "Executada", FAILED: "Falhou", PASS: "Aprovado", FAIL: "Reprovado",
  NOT_RUN: "Não executado",
};
export const label = (code: string) => LABELS[code] ?? code;
