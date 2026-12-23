import React from "react";
import { Box, Text } from "ink";

interface BannerProps {
  subtitle?: string;
  title?: string;
  icon?: string;
}

export function Banner({
  subtitle,
  title = "COMPLAINT SORTER",
  icon = "✉",
}: BannerProps) {
  return (
    <Box flexDirection="column" marginBottom={1}>
      <Box
        borderStyle="round"
        borderColor="cyan"
        paddingX={2}
        paddingY={0}
        flexDirection="column"
      >
        <Text bold color="cyanBright">
          {icon} {title}
        </Text>
        {subtitle ? <Text color="gray">{subtitle}</Text> : null}
      </Box>
    </Box>
  );
}
