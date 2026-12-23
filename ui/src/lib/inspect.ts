import type { AiCategory } from "./events.js";

export interface InspectHistoryCategory {
  category: AiCategory;
  count: number;
  recipients: string[];
  sent_at: string;
  log_file: string;
}

export interface InspectHistory {
  total_logged: number;
  email_count: number;
  last_sent_at: string;
  categories: InspectHistoryCategory[];
}
