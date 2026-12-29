import { readFile } from "node:fs/promises";
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

const enter = async (page: Page, person: string, view = "overview") => {
  await page.goto(`/portal/#${view}`);
  await page.getByRole("button", { name: person, exact: true }).click();
  await expect(page.getByRole("navigation", { name: "Visões" })).toBeVisible();
};
const headers = async (api: APIRequestContext, subject: string) => {
  const reply = await api.post("/api/v1/demo/token", { data: { subject } });
  return { authorization: `Bearer ${(await reply.json()).access_token}` };
};

test("as seis visões mostram números calculados no banco e o aviso de dados sintéticos", async ({ page, request }) => {
  const auth = await headers(request, "admin");
  const { data } = await (await request.get("/api/v1/dashboard/overview?period=30d", { headers: auth })).json();
  await enter(page, "Administração");
  const tile = page.locator(".tile", { hasText: "Pedidos" }).first().locator("strong");
  await expect(tile).toHaveText(data.order_count.toLocaleString("pt-BR"));
  for (const name of ["Pedidos", "Integrações ERP", "Incidentes e causa raiz", "Qualidade e entrega", "Executivo", "Visão geral"]) {
    await page.getByRole("link", { name, exact: true }).click();
    await expect(page.getByText("Dados sintéticos — ambiente de demonstração")).toBeVisible();
    await expect(page.locator(".state.error")).toHaveCount(0);
    await expect(page.getByText("Carregando…")).toHaveCount(0);
  }
});

test("um pedido percorre criação, confirmação, estoque, expedição e entrega, e o SAP simulado responde", async ({ page }) => {
  await enter(page, "Operação D001", "orders");
  await page.getByRole("button", { name: "Novo pedido" }).click();
  await page.getByLabel("Cliente").selectOption({ index: 1 });
  // Produto com sobra de estoque, para a alocação não cair em falta.
  const options = await page.getByLabel("Produto").locator("option").allTextContents();
  const available = options.findIndex((o) => Number(/(\d+) disponíveis/.exec(o)?.[1] ?? 0) >= 5);
  await page.getByLabel("Produto").selectOption({ index: available });
  await page.getByLabel("Quantidade").fill("2");
  await page.getByRole("button", { name: "Criar pedido" }).click();
  const status = page.getByTestId("order-status");
  await expect(status).toContainText("Validado");
  for (const [action, state] of [["Confirmar", "Confirmado"], ["Alocar estoque", "Alocado"], ["Expedir", "Em entrega"], ["Registrar entrega", "Entregue"]] as const) {
    await page.getByRole("button", { name: action, exact: true }).click();
    await expect(status).toContainText(state);
  }
  // O documento só aparece quando o worker recebe a resposta do SAP simulado.
  await expect(page.locator("dt", { hasText: "Documento SAP" }).locator("+ dd")).not.toContainText("ainda não", { timeout: 25_000 });
  await expect(page.locator(".timeline li")).not.toHaveCount(0);
});

test("trocar de identidade e de concessionária não mostra dado de outro tenant", async ({ page }) => {
  await enter(page, "Operação D002", "orders");
  await expect(page.locator("tbody tr").first()).toBeVisible();
  const codes = await page.locator("tbody tr td:nth-child(2)").allTextContents();
  expect(new Set(codes)).toEqual(new Set(["D002"]));
  await expect(page.getByLabel("Concessionária").locator("option")).toHaveCount(1);
  await page.getByRole("button", { name: "Sair" }).click();

  await page.getByRole("button", { name: "Administração", exact: true }).click();
  await page.getByLabel("Concessionária").selectOption({ label: "D001 · Norte Fictício" });
  await expect.poll(async () => [...new Set(await page.locator("tbody tr td:nth-child(2)").allTextContents())]).toEqual(["D001"]);
});

test("filtro de estado e exportação CSV usam o mesmo recorte", async ({ page }) => {
  await enter(page, "Operação D001", "orders");
  await page.getByLabel("Estado do pedido").selectOption("DELIVERED");
  await expect.poll(async () => [...new Set((await page.locator("tbody tr td:nth-child(3)").allTextContents()).map((t) => t.replace("✓", "")))]).toEqual(["Entregue"]);
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Exportar CSV" }).click()]);
  const lines = (await readFile(await download.path(), "utf-8")).trim().split("\n");
  expect(lines.length).toBeGreaterThan(1);
  for (const line of lines.slice(1)) expect(line).toContain("DELIVERED");
});

test("incidente é reconhecido, diagnosticado e resolvido só com causa raiz", async ({ page }) => {
  await enter(page, "Operação D001", "incidents");
  await page.getByLabel("Estado do incidente").selectOption("OPEN");
  await page.locator("tbody button.link").first().click();
  await page.getByRole("button", { name: "Sugerir diagnóstico" }).click();
  await expect(page.getByTestId("assistant")).toContainText("exige revisão humana");
  await expect(page.getByRole("button", { name: "Resolver" })).toHaveCount(0);
  await page.getByRole("button", { name: "Reconhecer" }).click();
  await expect(page.getByTestId("incident-status")).toContainText("Reconhecido");
  await expect(page.getByRole("button", { name: "Resolver" })).toBeDisabled();
  await page.getByLabel(/Código da causa/).fill("MASTER_DATA");
  await page.getByLabel("Causa raiz", { exact: true }).fill("Cadastro do item sem conta contábil definida.");
  await page.getByLabel("Prevenção").fill("Validar a conta contábil antes de liberar o item.");
  await page.getByRole("button", { name: "Resolver" }).click();
  await expect(page.getByTestId("incident-status")).toContainText("Resolvido");
});

test("quem pede a escrita não aprova; outra pessoa aprova pelo portal", async ({ page, request }) => {
  const operator = await headers(request, "operador.d001");
  const [found] = await (await request.get("/api/v1/exceptions?limit=1", { headers: operator })).json();
  const asked = await request.post("/api/v1/approvals", {
    headers: operator,
    data: {
      exception_id: found.exception_id, action: "cancel_billing_document", resource_id: found.document[0],
      payload: { BillingDocument: found.document[0] }, etag: '"1"',
    },
  });
  expect(asked.status(), await asked.text()).toBe(201);
  const { approval_id } = await asked.json();
  const own = await request.post(`/api/v1/approvals/${approval_id}/decision`, { headers: operator, data: { decision: "APPROVE", reason: "eu mesmo" } });
  expect(own.status()).toBe(403);

  await enter(page, "Gerência D001", "integrations");
  await page.getByLabel("Motivo da decisão").fill("evidência conferida");
  await page.getByRole("button", { name: "Aprovar", exact: true }).first().click();
  await expect(page.locator("tr", { hasText: "cancel_billing_document" }).first()).toContainText("Aprovada");
});

test("API fora do ar: sem dados mostra erro; com dados, avisa que estão velhos", async ({ page }) => {
  await enter(page, "Operação D001");
  await expect(page.locator(".tile").first()).toBeVisible();
  await page.route("**/api/v1/**", (route) => route.abort());
  // A visão geral atualiza a cada 30 s; mudar o período força a busca sem esperar.
  await page.getByLabel("Período").selectOption("7d");
  await expect(page.locator(".stale").first()).toContainText("A última atualização falhou");
  await expect(page.locator(".tile").first()).toBeVisible();
  await page.getByRole("link", { name: "Executivo" }).click();
  await expect(page.locator(".state.error").first()).toContainText("A API não respondeu");
  // Sem buscas pendentes: uma que terminasse agora recuperaria a tela e tiraria o botão do lugar.
  await page.waitForLoadState("networkidle");
  await page.unroute("**/api/v1/**");
  await page.getByRole("button", { name: "Tentar de novo" }).first().click();
  await expect(page.locator(".bars").first()).toBeVisible();
});

test("recorte vazio diz que está vazio, sem inventar zero por cento", async ({ page }) => {
  await page.route("**/api/v1/orders?**", (route) => route.fulfill({ json: { items: [], next_cursor: null } }));
  await enter(page, "Operação D001", "orders");
  await expect(page.getByText("Nenhum pedido com estes filtros.")).toBeVisible();
});

test("gráficos respondem ao teclado e têm tabela equivalente", async ({ page }) => {
  await enter(page, "Administração");
  const chart = page.getByRole("img", { name: /Pedidos e entregas/ });
  await chart.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.locator(".tip")).toContainText("Entregas");
  await page.getByText("Ver como tabela").first().click();
  await expect(page.locator("details table tbody tr").first()).toBeVisible();
});
