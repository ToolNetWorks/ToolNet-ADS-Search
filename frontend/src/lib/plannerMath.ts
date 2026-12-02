/**
 * Deterministic BigInt fixed-point rational calculator mirroring backend V2 formulas.
 * Uses exact arbitrary-precision BigInt numerators/denominators (no IEEE-754 float math
 * in financial calculations; rounds ONLY at final currency/count/rate output boundary).
 */

export type PlannerMode = "results_to_budget" | "budget_to_results";
export type PlannerGoalMetric = "impressions" | "reach" | "clicks" | "conversations";
export type ScenarioKey = "conservative" | "base" | "optimistic";

interface BigRational {
  num: bigint;
  den: bigint;
}

const ZERO_DEC_CURRENCIES = new Set([
  "BIF",
  "CLP",
  "DJF",
  "GNF",
  "ISK",
  "JPY",
  "KMF",
  "KRW",
  "PYG",
  "RWF",
  "UGX",
  "VND",
  "VUV",
  "XAF",
  "XOF",
  "XPF",
]);
const THREE_DEC_CURRENCIES = new Set(["BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"]);

function gcd(a: bigint, b: bigint): bigint {
  let x = a < 0n ? -a : a;
  let y = b < 0n ? -b : b;
  while (y !== 0n) {
    const t = x % y;
    x = y;
    y = t;
  }
  return x || 1n;
}

function norm(num: bigint, den: bigint): BigRational {
  if (den === 0n) throw new Error("Division by zero");
  const sign = den < 0n ? -1n : 1n;
  const n = num * sign;
  const d = den * sign;
  const g = gcd(n, d);
  return { num: n / g, den: d / g };
}

function parseRational(raw: string | null | undefined): BigRational | null {
  if (!raw) return null;
  const trimmed = raw.trim().replace(/,/g, "");
  if (!trimmed || !/^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$/.test(trimmed)) return null;
  const neg = trimmed.startsWith("-");
  const unsigned = trimmed.replace(/^[+-]/, "");
  const [intPart = "0", fracPart = ""] = unsigned.split(".");
  const scale = 10n ** BigInt(fracPart.length);
  const digits = BigInt(`${intPart}${fracPart}` || "0");
  return norm(neg ? -digits : digits, scale);
}

const rMul = (a: BigRational, b: BigRational): BigRational => norm(a.num * b.num, a.den * b.den);
const rDiv = (a: BigRational, b: BigRational): BigRational => norm(a.num * b.den, a.den * b.num);
const rCmp = (a: BigRational, b: BigRational): number => {
  const diff = a.num * b.den - b.num * a.den;
  return diff > 0n ? 1 : diff < 0n ? -1 : 0;
};

export function currencyDecimals(currency: string): number {
  const code = currency.trim().toUpperCase();
  if (ZERO_DEC_CURRENCIES.has(code)) return 0;
  if (THREE_DEC_CURRENCIES.has(code)) return 3;
  return 2;
}

function roundHalfUpToString(r: BigRational, decimals: number): string {
  const factor = 10n ** BigInt(decimals);
  const scaledNum = r.num * factor;
  const neg = scaledNum < 0n;
  const absNum = neg ? -scaledNum : scaledNum;
  const quotient = absNum / r.den;
  const remainder = absNum % r.den;
  const rounded = remainder * 2n >= r.den ? quotient + 1n : quotient;
  const str = rounded.toString();
  if (decimals === 0) return `${neg ? "-" : ""}${str}`;
  const padded = str.padStart(decimals + 1, "0");
  const head = padded.slice(0, padded.length - decimals);
  const tail = padded.slice(padded.length - decimals);
  return `${neg ? "-" : ""}${head}.${tail}`;
}

export interface ScenarioTripletInput {
  conservative: string;
  base: string;
  optimistic: string;
}

export interface InstantPlannerInput {
  mode: PlannerMode;
  targetMetric: PlannerGoalMetric;
  budgetInputType: "total" | "daily";
  targetResults: string;
  totalBudget: string;
  dailyBudget: string;
  days: string;
  currency: string;
  cpm: ScenarioTripletInput;
  frequency: ScenarioTripletInput;
  ctr: ScenarioTripletInput;
  cvr: ScenarioTripletInput;
}

export interface ScenarioCalcOutput {
  scenario: ScenarioKey;
  status: "AVAILABLE" | "PARTIAL" | "INSUFFICIENT_DATA";
  missingFields: string[];
  totalBudget: string | null;
  dailyBudget: string | null;
  impressions: string | null;
  reach: string | null;
  clicks: string | null;
  conversations: string | null;
  cpm: string | null;
  frequency: string | null;
  ctr: string | null;
  cvr: string | null;
  cpc: string | null;
  costPerConversation: string | null;
  costPerReach: string | null;
  costPer1000Reach: string | null;
}

export interface InstantPlannerOutput {
  status: "AVAILABLE" | "PARTIAL" | "INSUFFICIENT_DATA";
  missingFields: string[];
  validationErrors: string[];
  conservative: ScenarioCalcOutput;
  base: ScenarioCalcOutput;
  optimistic: ScenarioCalcOutput;
}

const R_1000: BigRational = { num: 1000n, den: 1n };
const R_1: BigRational = { num: 1n, den: 1n };
const R_0: BigRational = { num: 0n, den: 1n };

function validateBounds(
  input: InstantPlannerInput,
): string[] {
  const errors: string[] = [];
  const daysNum = Number(input.days);
  if (!/^\d+$/.test(input.days.trim()) || daysNum < 1 || daysNum > 3650) {
    errors.push("Số ngày chạy chiến dịch phải là số nguyên dương (1 – 3.650 ngày).");
  }
  if (input.mode === "results_to_budget") {
    const t = parseRational(input.targetResults);
    if (!t || rCmp(t, R_0) <= 0) {
      errors.push("Mục tiêu kết quả phải lớn hơn 0.");
    }
  } else {
    const rawBudget = input.budgetInputType === "daily" ? input.dailyBudget : input.totalBudget;
    const b = parseRational(rawBudget);
    if (!b || rCmp(b, R_0) <= 0) {
      errors.push("Ngân sách nhập phải lớn hơn 0.");
    }
  }
  const checkKey = (triplet: ScenarioTripletInput, fn: (v: BigRational, label: string) => void) => {
    (["conservative", "base", "optimistic"] as const).forEach((s) => {
      const val = parseRational(triplet[s]);
      if (val !== null) fn(val, s);
    });
  };
  checkKey(input.cpm, (v, s) => {
    if (rCmp(v, R_0) <= 0) errors.push(`CPM (${s}) phải > 0.`);
  });
  checkKey(input.frequency, (v, s) => {
    if (rCmp(v, R_1) < 0) errors.push(`Frequency (${s}) phải >= 1.`);
  });
  checkKey(input.ctr, (v, s) => {
    if (rCmp(v, R_0) <= 0 || rCmp(v, R_1) > 0) errors.push(`CTR (${s}) phải nằm trong (0, 1].`);
  });
  checkKey(input.cvr, (v, s) => {
    if (rCmp(v, R_0) <= 0 || rCmp(v, R_1) > 0) errors.push(`CVR trên Reach (${s}) phải nằm trong (0, 1].`);
  });
  return Array.from(new Set(errors));
}

function calcOneScenario(
  scenario: ScenarioKey,
  input: InstantPlannerInput,
  decPlaces: number,
): ScenarioCalcOutput {
  const days = parseRational(input.days);
  const validDays = days && rCmp(days, R_1) >= 0 ? days : null;

  const cpmRaw = parseRational(input.cpm[scenario]);
  const cpm = cpmRaw && rCmp(cpmRaw, R_0) > 0 ? cpmRaw : null;

  const freqRaw = parseRational(input.frequency[scenario]);
  const freq = freqRaw && rCmp(freqRaw, R_1) >= 0 ? freqRaw : null;

  const ctrRaw = parseRational(input.ctr[scenario]);
  const ctr = ctrRaw && rCmp(ctrRaw, R_0) > 0 && rCmp(ctrRaw, R_1) <= 0 ? ctrRaw : null;

  const cvrRaw = parseRational(input.cvr[scenario]);
  const cvr = cvrRaw && rCmp(cvrRaw, R_0) > 0 && rCmp(cvrRaw, R_1) <= 0 ? cvrRaw : null;

  let bRaw: BigRational | null = null;
  let dailyRaw: BigRational | null = null;
  let iRaw: BigRational | null = null;
  let rRaw: BigRational | null = null;
  let cRaw: BigRational | null = null;
  let nRaw: BigRational | null = null;

  if (validDays) {
    if (input.mode === "results_to_budget") {
      const target = parseRational(input.targetResults);
      if (target && rCmp(target, R_0) > 0) {
        if (input.targetMetric === "impressions") {
          iRaw = target;
          rRaw = freq ? rDiv(iRaw, freq) : null;
          cRaw = ctr ? rMul(iRaw, ctr) : null;
          nRaw = rRaw && cvr ? rMul(rRaw, cvr) : null;
          bRaw = cpm ? rDiv(rMul(iRaw, cpm), R_1000) : null;
        } else if (input.targetMetric === "reach") {
          rRaw = target;
          iRaw = freq ? rMul(rRaw, freq) : null;
          cRaw = iRaw && ctr ? rMul(iRaw, ctr) : null;
          nRaw = cvr ? rMul(rRaw, cvr) : null;
          bRaw = iRaw && cpm ? rDiv(rMul(iRaw, cpm), R_1000) : null;
        } else if (input.targetMetric === "clicks") {
          cRaw = target;
          iRaw = ctr ? rDiv(cRaw, ctr) : null;
          rRaw = iRaw && freq ? rDiv(iRaw, freq) : null;
          nRaw = rRaw && cvr ? rMul(rRaw, cvr) : null;
          bRaw = iRaw && cpm ? rDiv(rMul(iRaw, cpm), R_1000) : null;
        } else {
          nRaw = target;
          rRaw = cvr ? rDiv(nRaw, cvr) : null;
          iRaw = rRaw && freq ? rMul(rRaw, freq) : null;
          cRaw = iRaw && ctr ? rMul(iRaw, ctr) : null;
          bRaw = iRaw && cpm ? rDiv(rMul(iRaw, cpm), R_1000) : null;
        }
        dailyRaw = bRaw ? rDiv(bRaw, validDays) : null;
      }
    } else {
      const totalIn = parseRational(input.totalBudget);
      const dailyIn = parseRational(input.dailyBudget);
      if (input.budgetInputType === "daily" && dailyIn && rCmp(dailyIn, R_0) > 0) {
        dailyRaw = dailyIn;
        bRaw = rMul(dailyIn, validDays);
      } else if (input.budgetInputType === "total" && totalIn && rCmp(totalIn, R_0) > 0) {
        bRaw = totalIn;
        dailyRaw = rDiv(bRaw, validDays);
      }
      if (bRaw && cpm) {
        iRaw = rMul(rDiv(bRaw, cpm), R_1000);
        rRaw = freq ? rDiv(iRaw, freq) : null;
        cRaw = ctr ? rMul(iRaw, ctr) : null;
        nRaw = rRaw && cvr ? rMul(rRaw, cvr) : null;
      }
    }
  }

  const imprStr = iRaw ? roundHalfUpToString(iRaw, 0) : null;
  const reachStr = rRaw ? roundHalfUpToString(rRaw, 0) : null;
  const clicksStr = cRaw ? roundHalfUpToString(cRaw, 0) : null;
  const convStr = nRaw ? roundHalfUpToString(nRaw, 0) : null;

  const cpcRaw =
    bRaw && cRaw && rCmp(cRaw, R_0) > 0 && clicksStr !== "0" ? rDiv(bRaw, cRaw) : null;
  const cpconvRaw =
    bRaw && nRaw && rCmp(nRaw, R_0) > 0 && convStr !== "0" ? rDiv(bRaw, nRaw) : null;
  const cprRaw =
    bRaw && rRaw && rCmp(rRaw, R_0) > 0 && reachStr !== "0" ? rDiv(bRaw, rRaw) : null;
  const cp1kRaw =
    cprRaw ? rMul(cprRaw, R_1000) : null;

  const requiredMap: Record<PlannerGoalMetric, string[]> = {
    impressions: ["cpm"],
    reach: ["cpm", "frequency"],
    clicks: ["cpm", "ctr"],
    conversations: ["cpm", "frequency", "cvr"],
  };
  const present: Record<string, boolean> = {
    cpm: cpm !== null,
    frequency: freq !== null,
    ctr: ctr !== null,
    cvr: cvr !== null,
  };
  const missing: string[] = [];
  for (const reqKey of requiredMap[input.targetMetric]) {
    if (!present[reqKey]) missing.push(reqKey);
  }
  for (const key of ["cpm", "frequency", "ctr", "cvr"]) {
    if (!present[key] && !missing.includes(key)) missing.push(key);
  }

  const primaryOk =
    bRaw !== null &&
    {
      impressions: imprStr !== null,
      reach: reachStr !== null,
      clicks: clicksStr !== null,
      conversations: convStr !== null,
    }[input.targetMetric];

  const status: "AVAILABLE" | "PARTIAL" | "INSUFFICIENT_DATA" = !primaryOk
    ? "INSUFFICIENT_DATA"
    : missing.length > 0
      ? "PARTIAL"
      : "AVAILABLE";

  return {
    scenario,
    status,
    missingFields: missing,
    totalBudget: bRaw ? roundHalfUpToString(bRaw, decPlaces) : null,
    dailyBudget: dailyRaw ? roundHalfUpToString(dailyRaw, decPlaces) : null,
    impressions: imprStr,
    reach: reachStr,
    clicks: clicksStr,
    conversations: convStr,
    cpm: cpm ? roundHalfUpToString(cpm, decPlaces) : null,
    frequency: freq ? roundHalfUpToString(freq, 2) : null,
    ctr: ctr ? roundHalfUpToString(ctr, 4) : null,
    cvr: cvr ? roundHalfUpToString(cvr, 4) : null,
    cpc: cpcRaw ? roundHalfUpToString(cpcRaw, decPlaces) : null,
    costPerConversation: cpconvRaw ? roundHalfUpToString(cpconvRaw, decPlaces) : null,
    costPerReach: cprRaw ? roundHalfUpToString(cprRaw, decPlaces) : null,
    costPer1000Reach: cp1kRaw ? roundHalfUpToString(cp1kRaw, decPlaces) : null,
  };
}

export function calculateInstantPlanner(input: InstantPlannerInput): InstantPlannerOutput {
  const validationErrors = validateBounds(input);
  const decimals = currencyDecimals(input.currency);
  const conservative = calcOneScenario("conservative", input, decimals);
  const base = calcOneScenario("base", input, decimals);
  const optimistic = calcOneScenario("optimistic", input, decimals);
  return {
    status: base.status,
    missingFields: base.missingFields,
    validationErrors,
    conservative,
    base,
    optimistic,
  };
}
