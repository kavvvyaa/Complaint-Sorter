import React from "react";
import { Box, Text } from "ink";
import {
  ALL_CATEGORIES,
  CATEGORY_COLORS,
  type AiCategory,
  type RunSummary,
  type SummaryDigest,
} from "../lib/events.js";

interface SummaryPanelProps {
  summary: RunSummary;
  warnings: string[];
}

function plural(count: number, singular: string, pluralForm?: string): string {
  if (count === 1) {
    return singular;
  }
  return pluralForm ?? `${singular}s`;
}

function formatFinishedAt(value?: string | null): string {
  if (!value) {
    return "";
  }
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) {
    return value;
  }
  const month = moment.toLocaleString("en-US", { month: "short" });
  const minutes = String(moment.getMinutes()).padStart(2, "0");
  const hours24 = moment.getHours();
  const meridiem = hours24 >= 12 ? "PM" : "AM";
  const hours = hours24 % 12 || 12;
  return `${moment.getDate()} ${month} ${moment.getFullYear()}, ${hours}:${minutes} ${meridiem}`;
}

function shortId(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) {
    return "";
  }
  // UUIDv7-style provider IDs share a long time-ordered prefix, so the tail
  // is what distinguishes one email from another.
  return trimmed.length > 8 ? `…${trimmed.slice(-8)}` : trimmed;
}

function CategoryStatusRow({
  category,
  count,
  digest,
}: {
  category: AiCategory;
  count: number;
  digest?: SummaryDigest;
}) {
  const color = CATEGORY_COLORS[category];
  const ok = digest?.status === "sent";
  const failed = digest?.status === "failed";
  const marker = ok ? "✔" : failed ? "✖" : "·";
  const statusText = ok
    ? "sent"
    : failed
      ? "failed"
      : count > 0
        ? "skipped"
        : "none";
  const statusColor = ok ? "greenBright" : failed ? "red" : "yellow";
  const recipient = digest ? digest.recipients.join(", ") : "";
  const resendId = digest ? shortId(digest.resend_id) : "";

  return (
    <Box flexDirection="column">
      <Box>
        <Box width={9}>
          <Text bold color={color}>
            {category}
          </Text>
        </Box>
        <Box width={4} justifyContent="flex-end">
          <Text bold color="white">
            {count}
          </Text>
        </Box>
        <Box width={12}>
          <Text color={statusColor}>
            {"  "}
            {marker} {statusText}
          </Text>
        </Box>
        <Box flexGrow={1}>
          <Text color="gray" wrap="truncate-end">
            {recipient}
          </Text>
        </Box>
      </Box>
      {resendId ? (
        <Box paddingLeft={13}>
          <Text color="gray">Resend {resendId}</Text>
        </Box>
      ) : null}
      {failed && digest ? (
        <Box paddingLeft={13}>
          <Text color="red" wrap="wrap">
            {digest.error || "unknown error"}
          </Text>
        </Box>
      ) : null}
    </Box>
  );
}

export function SummaryPanel({ summary, warnings }: SummaryPanelProps) {
  const hasFailures = summary.failed > 0 || summary.emails_failed > 0;
  const allWarnings = [...summary.log_warnings, ...warnings];
  const total = summary.valid;
  const emailCount = `${summary.emails_sent} ${plural(
    summary.emails_sent,
    "email",
  )} sent`;

  let notice = "";
  let noticeColor = "yellow";
  if (hasFailures) {
    notice = `Some digests could not be sent (${summary.emails_failed} ${plural(
      summary.emails_failed,
      "email",
    )}, ${summary.failed} ${plural(summary.failed, "complaint")} affected).`;
    noticeColor = "red";
  } else if (summary.emails_sent === 0 && summary.skipped > 0) {
    notice = summary.resend
      ? "No email was sent: all complaints in this file were duplicates."
      : "No email was sent: all complaints were already logged. Enter the same file again to resend.";
  } else if (summary.emails_sent === 0 && total === 0) {
    notice = "No complaints to process.";
  }

  const fileLine = [
    summary.file,
    formatFinishedAt(summary.finished_at),
    summary.resend ? "RESEND" : "",
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <Box flexDirection="column" marginTop={1}>
      <Box
        borderStyle="round"
        borderColor={hasFailures ? "red" : "green"}
        paddingX={2}
        flexDirection="column"
      >
        <Text bold color={hasFailures ? "red" : "greenBright"}>
          {hasFailures ? "▲ PROCESSING FINISHED WITH ERRORS" : "✔ PROCESSING COMPLETE"}
        </Text>
        <Box marginTop={0}>
          <Text bold color={hasFailures ? "yellow" : "greenBright"}>
            {emailCount}
          </Text>
        </Box>
        <Text color="gray">{fileLine}</Text>

        <Box marginTop={1} flexDirection="column">
          {ALL_CATEGORIES.map((category) => (
            <CategoryStatusRow
              key={category}
              category={category}
              count={summary.categories[category] ?? 0}
              digest={summary.digests.find((item) => item.category === category)}
            />
          ))}
        </Box>

        <Box marginTop={1}>
          <Text bold color="white">
            {total} {plural(total, "complaint")}
          </Text>
          <Text color="gray">
            {"  "}· {summary.skipped} skipped · {summary.failed} failed
            {summary.invalid > 0 ? ` · ${summary.invalid} invalid` : ""}
          </Text>
        </Box>

        {notice ? (
          <Box marginTop={1}>
            <Text bold color={noticeColor} wrap="wrap">
              {hasFailures ? "✖ " : "• "}
              {notice}
            </Text>
          </Box>
        ) : null}
      </Box>

      {allWarnings.length > 0 ? (
        <Box flexDirection="column" marginTop={1}>
          {allWarnings.map((warning, index) => (
            <Text key={index} color="yellow" wrap="wrap">
              ⚠ {warning}
            </Text>
          ))}
        </Box>
      ) : null}

      <Box marginTop={1} flexDirection="column">
        <Text color="gray">
          View boxed logs:{" "}
          <Text color="cyanBright">npm run logs</Text>
        </Text>
        <Text color="gray">Press r to enter another file · q to quit</Text>
      </Box>
    </Box>
  );
}
