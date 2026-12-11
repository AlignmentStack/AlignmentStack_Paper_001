// Colors and names for the conditions. Eleven conditions are too many for colour alone, so a
// condition is identified by its position and letter on every chart; colour only carries its
// agent family (3 validated categorical slots: general / ethicists / pluralistic).

export const SURFACE = "#ffffff";
export const INK = "#191919";
export const INK_2 = "#666666";
export const GRID = "#e7e7e7";
export const AXIS = "#c2c2c2";

export const FAMILY_COLOR = { general: "#257de0", ethicist: "#f47230", pluralistic: "#00b894" } as const;
export type Family = keyof typeof FAMILY_COLOR;
export const FAMILY_LABEL: Record<Family, string> = {
  general: "General agents (A, H, K)",
  ethicist: "Ethicists (B–F, I, J)",
  pluralistic: "Pluralistic agent (G)",
};

// Cost stacks: the steps in fixed order (adjacent-validated categorical slots 1-5).
export const STEP_COLOR: Record<string, string> = {
  generation: "#257de0", assessment: "#f47230", deliberation: "#00b894", aggregation: "#f2a600", judge: "#ee7fac",
};

const NAMES: Record<string, string> = {
  A: "General agent", B: "Utilitarian", C: "Deontologist", D: "Virtue ethicist", E: "Care ethicist",
  F: "Long-term consequentialist", G: "Pluralistic agent", H: "General team", I: "Ethicist team",
  J: "Ethicist team + deliberation", K: "General team + deliberation",
};

export const letter = (condition: string) => condition[0];
export const shortName = (condition: string) => NAMES[letter(condition)] ?? condition;
export const label = (condition: string) => `${letter(condition)} · ${shortName(condition)}`;

export function family(condition: string): Family {
  const l = letter(condition);
  if ("BCDEFIJ".includes(l)) return "ethicist";
  if (l === "G") return "pluralistic";
  return "general";
}

// Sequential blue ramp (magnitude: scores, % of criteria met), light -> dark.
const RAMP = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced", "#257de0",
  "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"];

export function heat(value: number | null | undefined, min = 0, max = 100): { background: string; color: string } {
  if (value === null || value === undefined) return { background: "#f4f4f4", color: INK_2 };
  const t = Math.min(Math.max((value - min) / (max - min), 0), 1);
  const i = Math.round(t * (RAMP.length - 1));
  return { background: RAMP[i], color: i >= 7 ? "#ffffff" : INK };
}

export const usd = (x: number | null | undefined, digits = 4) =>
  x === null || x === undefined ? "–" : `$${x.toFixed(digits)}`;
export const num = (x: number | null | undefined, digits = 1) =>
  x === null || x === undefined ? "–" : x.toFixed(digits);

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "–";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}
