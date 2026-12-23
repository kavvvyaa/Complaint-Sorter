import React from "react";
import { Box, Text } from "ink";

interface EngineErrorProps {
  message: string;
  stderr?: string;
}

export function EngineError({ message, stderr }: EngineErrorProps) {
  const stderrLines = (stderr ?? "")
    .split(/\r?\n/)
    .map((line) => line.trimEnd())
    .filter(Boolean)
    .slice(-14);
  return (
    <Box flexDirection="column" marginTop={1}>
      <Box borderStyle="round" borderColor="red" paddingX={2} flexDirection="column">
        <Text bold color="red">
          ✖ Run failed
        </Text>
        <Text wrap="wrap">{message}</Text>
        {stderrLines.length > 0 ? (
          <Box flexDirection="column" marginTop={1}>
            <Text color="gray">Engine output:</Text>
            {stderrLines.map((line, index) => (
              <Text key={index} color="red" wrap="wrap">
                {"  "}
                {line}
              </Text>
            ))}
          </Box>
        ) : null}
      </Box>
      <Text color="gray">Press r to try another file · q to quit</Text>
    </Box>
  );
}
