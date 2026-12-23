import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

export const UI_DIR = path.resolve(HERE, "..", "..");
export const PROJECT_ROOT = path.resolve(UI_DIR, "..");
export const LOG_DIR = path.join(PROJECT_ROOT, "logs");
export const SORTED_DIR = path.join(PROJECT_ROOT, "sorted");

export function resolvePython(): string {
  if (process.env.PYTHON_BIN) {
    return process.env.PYTHON_BIN;
  }
  const candidates =
    process.platform === "win32"
      ? [path.join(PROJECT_ROOT, ".venv", "Scripts", "python.exe")]
      : [
          path.join(PROJECT_ROOT, ".venv", "bin", "python"),
          path.join(PROJECT_ROOT, ".venv", "bin", "python3"),
        ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return process.platform === "win32" ? "python" : "python3";
}

export function cleanPathInput(input: string): string {
  let cleaned = input.trim();
  if (
    cleaned.length >= 2 &&
    ((cleaned.startsWith('"') && cleaned.endsWith('"')) ||
      (cleaned.startsWith("'") && cleaned.endsWith("'")))
  ) {
    cleaned = cleaned.slice(1, -1).trim();
  }
  if (cleaned === "~") {
    cleaned = os.homedir();
  } else if (cleaned.startsWith("~/") || cleaned.startsWith("~\\")) {
    cleaned = path.join(os.homedir(), cleaned.slice(2));
  }
  return cleaned;
}

export function resolveComplaintPath(input: string): string {
  const cleaned = cleanPathInput(input);
  return path.isAbsolute(cleaned) ? cleaned : path.resolve(PROJECT_ROOT, cleaned);
}

export function displayPath(absolutePath: string): string {
  const relative = path.relative(PROJECT_ROOT, absolutePath);
  if (!relative.startsWith("..") && !path.isAbsolute(relative)) {
    return relative;
  }
  return absolutePath;
}
