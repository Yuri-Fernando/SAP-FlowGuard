import { describe, expect, it } from "vitest";
import { duration, EMPTY, label, pct, short, ticks } from "./format";

describe("format", () => {
  it("não transforma ausência de dado em zero", () => {
    expect(pct(null)).toBe(EMPTY);
    expect(pct(0)).toBe("0%");
    expect(duration(undefined)).toBe(EMPTY);
  });

  it("escolhe a unidade da duração", () => {
    expect(duration(42)).toBe("42 s");
    expect(duration(600)).toBe("10 min");
    expect(duration(7200)).toBe("2 h");
    expect(duration(604_800)).toBe("7 dias");
  });

  it("compacta só a partir de dez mil", () => {
    expect(short(9_999)).toBe("9.999");
    expect(short(12_900)).toMatch(/12,9\smil/);
  });

  it("gera eixo redondo que cobre o máximo", () => {
    expect(ticks(31)).toEqual([0, 10, 20, 30, 40]);
    expect(ticks(0)).toEqual([0, 1]);
    for (const max of [0.3, 7, 99, 4321]) expect(ticks(max).at(-1)).toBeGreaterThanOrEqual(max);
  });

  it("mostra o código quando não há tradução", () => {
    expect(label("NOVO_ESTADO")).toBe("NOVO_ESTADO");
  });
});
