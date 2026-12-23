export type AiCategory = "HOSTEL" | "FEES" | "EXAMS" | "OTHER";

export interface AiPublicResult {
  category: AiCategory;
  summary: string;
}

export interface ReadEvent {
  event: "read";
  file: string;
  path: string;
  total: number;
  invalid: number;
  headers: string[];
  resend?: boolean;
}

export interface StartEvent {
  event: "start";
  file: string;
  total: number;
  resend?: boolean;
}

export interface AiEvent {
  event: "ai";
  index: number;
  total: number;
  name: string;
  category: AiCategory;
  result: AiPublicResult;
  source: "ai" | "fallback";
  error?: string;
}

export interface SkipEvent {
  event: "skip";
  index: number;
  total: number;
  name: string;
  category: AiCategory;
  reason: string;
}

export interface DigestSendingEvent {
  event: "digest_sending";
  category: AiCategory;
  count: number;
  recipients: string[];
}

export interface DigestSentEvent {
  event: "digest_sent";
  category: AiCategory;
  count: number;
  skipped: number;
  recipients: string[];
  resend_id: string;
  subject: string;
}

export interface DigestFailedEvent {
  event: "digest_failed";
  category: AiCategory;
  count: number;
  recipients: string[];
  subject: string;
  error: string;
}

export interface WarningEvent {
  event: "warning";
  message: string;
}

export interface SummaryDigest {
  category: AiCategory;
  status: "sent" | "failed";
  count: number;
  skipped: number;
  recipients: string[];
  resend_id: string;
  subject: string;
  error: string;
}

export interface RunSummary {
  file: string;
  resend?: boolean;
  valid: number;
  emails_sent: number;
  emails_failed: number;
  complaints_sent: number;
  skipped: number;
  failed: number;
  invalid: number;
  categories: Record<AiCategory, number>;
  digests: SummaryDigest[];
  log_files: string[];
  log_warnings: string[];
  finished_at?: string | null;
  output_dir?: string;
  log_dir?: string;
}

export interface DoneEvent {
  event: "done";
  summary: RunSummary;
}

export type EngineEvent =
  | ReadEvent
  | StartEvent
  | AiEvent
  | SkipEvent
  | DigestSendingEvent
  | DigestSentEvent
  | DigestFailedEvent
  | WarningEvent
  | DoneEvent;

export const CATEGORY_COLORS: Record<AiCategory, string> = {
  HOSTEL: "cyan",
  FEES: "green",
  EXAMS: "magenta",
  OTHER: "yellow",
};

export const CATEGORY_LABELS: Record<AiCategory, string> = {
  HOSTEL: "Hostel",
  FEES: "Fees / Account Section",
  EXAMS: "Exam Cell",
  OTHER: "Other",
};

export const ALL_CATEGORIES: AiCategory[] = ["HOSTEL", "FEES", "EXAMS", "OTHER"];

export function isAiCategory(value: string): value is AiCategory {
  return (ALL_CATEGORIES as string[]).includes(value);
}

export function parseEngineEvent(line: string): EngineEvent | null {
  const trimmed = line.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = JSON.parse(trimmed) as { event?: unknown };
    if (typeof parsed !== "object" || parsed === null || typeof parsed.event !== "string") {
      return null;
    }
    return parsed as EngineEvent;
  } catch {
    return null;
  }
}
