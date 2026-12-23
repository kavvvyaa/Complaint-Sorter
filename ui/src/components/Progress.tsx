import React from "react";
import { Box, Text } from "ink";
import Spinner from "ink-spinner";

interface ProgressProps {
  processed: number;
  total: number;
  status: string;
}

export function Progress({ processed, total, status }: ProgressProps) {
  const barWidth = 28;
  const ratio = total > 0 ? Math.min(1, processed / total) : 0;
  const filled = Math.round(ratio * barWidth);
  const bar = "█".repeat(filled) + "░".repeat(barWidth - filled);
  return (
    <Box borderStyle="round" borderColor="blue" paddingX={2} flexDirection="column" marginBottom={1}>
      <Box>
        <Text color="cyanBright">
          <Spinner type="dots" />
        </Text>
        <Text bold> Processing complaints</Text>
        <Text color="gray">
          {"  "}
          {processed}/{total || "?"}
        </Text>
      </Box>
      <Box marginTop={0}>
        <Text color="green">{bar}</Text>
        <Text color="gray"> {Math.round(ratio * 100)}%</Text>
      </Box>
      <Text color="gray" wrap="wrap">
        {status}
      </Text>
    </Box>
  );
}
