import React from "react";
import { Box, Text } from "ink";
import { CATEGORY_COLORS } from "../lib/events.js";
import type { InspectHistory } from "../lib/inspect.js";
import { displayPath } from "../lib/paths.js";

interface HistoryPanelProps {
  file: string;
  total: number;
  history: InspectHistory | null;
}

function shortSentAt(value: string): string {
  const match = value.match(/^(\d{1,2} [A-Za-z]{3}) \d{4}, (.+)$/);
  return match ? `${match[1]}, ${match[2]}` : value;
}

export function HistoryPanel({ file, total, history }: HistoryPanelProps) {
  const displayFile = file ? displayPath(file) : "complaint file";

  return (
    <Box
      borderStyle="round"
      borderColor="yellow"
      paddingX={2}
      flexDirection="column"
    >
      <Text bold color="yellow">
        ⚠ This file was already processed
      </Text>
      <Text color="gray">{displayFile}</Text>

      {history ? (
        <>
          <Box marginTop={1}>
            <Text bold color="white">
              {total} {total === 1 ? "complaint" : "complaints"} in file
            </Text>
            <Text color="gray">
              {"  "}· {history.email_count}{" "}
              {history.email_count === 1 ? "email" : "emails"} sent
            </Text>
            {history.total_logged !== total ? (
              <Text color="yellow">
                {"  "}· {history.total_logged} previously emailed
              </Text>
            ) : null}
          </Box>
          <Text color="gray">
            Last email sent {history.last_sent_at || "time not recorded"}
          </Text>

          <Box marginTop={1} flexDirection="column">
            <Box>
              <Box width={10}>
                <Text color="gray">CATEGORY</Text>
              </Box>
              <Box width={7} justifyContent="flex-end">
                <Text color="gray">COUNT</Text>
              </Box>
              <Box flexGrow={1} paddingLeft={1}>
                <Text color="gray">RECIPIENT</Text>
              </Box>
              <Box width={16} justifyContent="flex-end">
                <Text color="gray">SENT</Text>
              </Box>
            </Box>
            {history.categories.map((entry) => (
              <Box key={entry.category}>
                <Box width={10}>
                  <Text bold color={CATEGORY_COLORS[entry.category]}>
                    {entry.category}
                  </Text>
                </Box>
                <Box width={7} justifyContent="flex-end">
                  <Text bold color="white">
                    {entry.count}
                  </Text>
                </Box>
                <Box flexGrow={1} paddingLeft={1}>
                  <Text color="gray" wrap="truncate-end">
                    {entry.recipients.join(", ") || "n/a"}
                  </Text>
                </Box>
                <Box width={16} justifyContent="flex-end">
                  <Text color="gray">
                    {shortSentAt(entry.sent_at) || "not recorded"}
                  </Text>
                </Box>
              </Box>
            ))}
          </Box>

          <Box marginTop={1}>
            <Text color="gray">Enter: choose another file · q: quit</Text>
          </Box>
        </>
      ) : (
        <>
          <Text color="gray">No earlier log details found for this file.</Text>
          <Box marginTop={1}>
            <Text color="gray">Enter: choose another file · q: quit</Text>
          </Box>
        </>
      )}
    </Box>
  );
}
