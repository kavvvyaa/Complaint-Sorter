import React, { useState } from "react";
import fs from "node:fs";
import path from "node:path";
import { Box, Text, useApp, useInput } from "ink";
import { Banner } from "./components/Banner.js";
import { CATEGORY_COLORS, isAiCategory } from "./lib/events.js";
import { LOG_DIR, displayPath } from "./lib/paths.js";

interface LogBoxItem {
  id: string;
  file: string;
  inputFile: string;
  category: string;
  color: string;
  recipient: string;
  sent: number;
  skipped: number;
  lines: string[];
}

interface LoadedLogs {
  boxes: LogBoxItem[];
  files: string[];
  warnings: string[];
}

function isTopBorder(line: string): boolean {
  return line.startsWith("┌") || line.startsWith("╭");
}

function isBottomBorder(line: string): boolean {
  return line.startsWith("└") || line.startsWith("╰");
}

function parseBox(
  chunk: string[],
  file: string,
  index: number,
): LogBoxItem | null {
  const joined = chunk.join("\n");
  const categoryMatch = joined.match(/CATEGORY\s*:\s*([A-Za-z_]+)/);
  if (!categoryMatch) {
    return null;
  }
  const category = categoryMatch[1].toUpperCase();
  const recipientMatch = joined.match(/Recipient\s*:\s*([^\n│]+)/);
  const sentMatch = joined.match(/\bSent\s*:\s*(\d+)/);
  const skippedMatch = joined.match(/\bSkipped\s*:\s*(\d+)/);
  const inputFile = chunk[0]
    .replace(/^[┌╭]─\s*/, "")
    .replace(/\s*─+[┐╮]\s*$/, "")
    .trim();
  const color = isAiCategory(category) ? CATEGORY_COLORS[category] : "cyan";
  return {
    id: `${file}-${index}`,
    file,
    inputFile,
    category,
    color,
    recipient: recipientMatch ? recipientMatch[1].trim() : "",
    sent: sentMatch ? Number(sentMatch[1]) : 0,
    skipped: skippedMatch ? Number(skippedMatch[1]) : 0,
    lines: chunk,
  };
}

function loadLogBoxes(logDir: string): LoadedLogs {
  if (!fs.existsSync(logDir) || !fs.statSync(logDir).isDirectory()) {
    return { boxes: [], files: [], warnings: [] };
  }
  const files = fs
    .readdirSync(logDir)
    .filter((name) => name.toLowerCase().endsWith(".log"))
    .sort();
  const boxes: LogBoxItem[] = [];
  const warnings: string[] = [];

  for (const file of files) {
    let text: string;
    try {
      text = fs.readFileSync(path.join(logDir, file), "utf8");
    } catch (error) {
      warnings.push(`Could not read ${file}: ${String(error)}`);
      continue;
    }
    if (text.startsWith("\uFEFF")) {
      text = text.slice(1);
    }
    const lines = text.split(/\r?\n/);
    let current: string[] | null = null;
    let startLine = 0;
    let unrecognized = 0;
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      if (isTopBorder(line)) {
        current = [line];
        startLine = index + 1;
        continue;
      }
      if (current) {
        current.push(line);
        if (isBottomBorder(line)) {
          const box = parseBox(current, file, index);
          if (box) {
            boxes.push(box);
          } else {
            warnings.push(`${file}: could not parse box starting at line ${startLine}`);
          }
          current = null;
        }
        continue;
      }
      if (line.trim()) {
        unrecognized += 1;
      }
    }
    if (current) {
      warnings.push(`${file}: unclosed box starting at line ${startLine}`);
    }
    if (unrecognized > 0) {
      warnings.push(`${file}: ignored ${unrecognized} line(s) outside boxed tables`);
    }
  }
  return { boxes, files, warnings };
}

interface LogsAppProps {
  initialFile?: string;
}

interface InitialLogSelection {
  logFile: string | null;
  notice: string;
}

function resolveInitialLog(
  loaded: LoadedLogs,
  initialFile?: string,
): InitialLogSelection {
  if (!initialFile) {
    return { logFile: null, notice: "" };
  }
  const wanted = path.basename(initialFile).toLowerCase();
  const direct = loaded.files.find((file) => file.toLowerCase() === wanted);
  if (direct) {
    return { logFile: direct, notice: "" };
  }
  const byInput = loaded.boxes.find(
    (box) => path.basename(box.inputFile).toLowerCase() === wanted,
  );
  if (byInput) {
    return { logFile: byInput.file, notice: "" };
  }
  return {
    logFile: null,
    notice: `No log file found for "${initialFile}". Choose a log file below.`,
  };
}

function lineNode(line: string, box: LogBoxItem, index: number): React.ReactNode {
  if (isTopBorder(line) || isBottomBorder(line)) {
    return (
      <Text key={index} color={box.color} bold>
        {line}
      </Text>
    );
  }
  if (line.startsWith("├")) {
    return (
      <Text key={index} color={box.color}>
        {line}
      </Text>
    );
  }
  if (line.startsWith("│")) {
    const trimmed = line.trim();
    if (
      /^│\s*#\s*│/.test(trimmed) ||
      /^│\s*#\s/.test(trimmed) ||
      /^│\s*Complaint ID\s*│/.test(trimmed)
    ) {
      return (
        <Text key={index} color="white" bold>
          {line}
        </Text>
      );
    }
    if (/^│\s*CATEGORY\s*:/.test(trimmed)) {
      return (
        <Text key={index} color={box.color} bold wrap="wrap">
          {line}
        </Text>
      );
    }
    const colon = line.indexOf(":");
    if (colon !== -1 && /^│\s*(Recipient|Sent at|Sent|Skipped)\b/.test(trimmed)) {
      return (
        <Text key={index} wrap="wrap">
          <Text color={box.color} bold>
            {line.slice(0, colon + 1)}
          </Text>
          <Text color="white">{line.slice(colon + 1)}</Text>
        </Text>
      );
    }
    // Table headers, data rows and wrapped continuation lines are all white.
    return (
      <Text key={index} color="white" wrap="wrap">
        {line}
      </Text>
    );
  }
  return (
    <Text key={index} color="gray" wrap="wrap">
      {line}
    </Text>
  );
}

export default function LogsApp({ initialFile }: LogsAppProps) {
  const [loaded] = useState<LoadedLogs>(() => loadLogBoxes(LOG_DIR));
  const [initialSelection] = useState<InitialLogSelection>(() =>
    resolveInitialLog(loaded, initialFile),
  );
  const [activeLog, setActiveLog] = useState<string | null>(
    initialSelection.logFile,
  );
  const [selectionIndex, setSelectionIndex] = useState<number>(() => {
    if (!initialSelection.logFile) {
      return 0;
    }
    const found = loaded.files.findIndex(
      (file) => file === initialSelection.logFile,
    );
    return found === -1 ? 0 : found;
  });
  const [notice, setNotice] = useState(initialSelection.notice);
  const [page, setPage] = useState(0);
  const { exit } = useApp();

  const logBoxes = activeLog
    ? loaded.boxes.filter((box) => box.file === activeLog)
    : [];
  const safePage =
    logBoxes.length === 0 ? 0 : Math.min(page, logBoxes.length - 1);
  const currentBox = logBoxes[safePage];

  const boxCountFor = (file: string) =>
    loaded.boxes.filter((box) => box.file === file).length;

  useInput((input, key) => {
    const lowered = input.toLowerCase();
    if (lowered === "q") {
      exit();
      return;
    }
    if (activeLog === null) {
      if (key.upArrow || lowered === "k") {
        setSelectionIndex((previous) => Math.max(0, previous - 1));
        return;
      }
      if (key.downArrow || lowered === "j") {
        setSelectionIndex((previous) =>
          Math.min(Math.max(0, loaded.files.length - 1), previous + 1),
        );
        return;
      }
      if (key.return) {
        const chosen = loaded.files[selectionIndex];
        if (chosen) {
          setActiveLog(chosen);
          setPage(0);
          setNotice("");
        }
      }
      return;
    }
    if (lowered === "b" || key.escape) {
      const found = loaded.files.findIndex((file) => file === activeLog);
      setSelectionIndex(found === -1 ? 0 : found);
      setActiveLog(null);
      return;
    }
    if (key.leftArrow || lowered === "p") {
      setPage(Math.max(0, safePage - 1));
      return;
    }
    if (key.rightArrow || lowered === "n") {
      setPage(Math.min(Math.max(0, logBoxes.length - 1), safePage + 1));
    }
  });

  return (
    <Box flexDirection="column" paddingX={1}>
      <Banner icon="☰" title="SORTED COMPLAINT LOG" />

      {loaded.files.length === 0 ? (
        <Box borderStyle="round" borderColor="yellow" paddingX={2} flexDirection="column">
          <Text bold color="yellow">
            No boxed log entries found.
          </Text>
          <Text color="gray">
            Logs are written to {displayPath(LOG_DIR)} after a digest email is sent successfully.
          </Text>
          <Text color="gray">
            Start a run with: <Text color="cyanBright">npm run start</Text>
          </Text>
        </Box>
      ) : activeLog === null ? (
        <Box borderStyle="round" borderColor="cyan" paddingX={2} flexDirection="column">
          <Text bold color="cyanBright">
            Select a log file
          </Text>
          <Text color="gray">Log folder: {displayPath(LOG_DIR)}</Text>
          {notice ? <Text color="yellow">{notice}</Text> : null}
          <Box marginTop={1} flexDirection="column">
            {loaded.files.map((file, index) => {
              const selected = index === selectionIndex;
              return (
                <Box key={file}>
                  <Text
                    color={selected ? "cyanBright" : "gray"}
                    bold={selected}
                    inverse={selected}
                  >
                    {selected ? " ❯ " : "   "}
                    {file}
                  </Text>
                  <Text color="gray">  {boxCountFor(file)} box(es)</Text>
                </Box>
              );
            })}
          </Box>
          <Box marginTop={1}>
            <Text color="gray">↑/↓ to choose · Enter to open · q to quit</Text>
          </Box>
        </Box>
      ) : !currentBox ? (
        <Box borderStyle="round" borderColor="yellow" paddingX={2} flexDirection="column">
          <Text bold color="yellow">
            No log boxes in {activeLog}.
          </Text>
          <Text color="gray">Press b to choose another log file · q to quit.</Text>
        </Box>
      ) : (
        <Box flexDirection="column">
          <Text color="gray">
            Box {safePage + 1} of {logBoxes.length}
            {"  "}·{"  "}file: <Text color="cyanBright">{currentBox.file}</Text>
            {"  "}·{"  "}input: <Text color="white">{currentBox.inputFile}</Text>
            {"  "}·{"  "}recipient: <Text color="white">{currentBox.recipient || "—"}</Text>
          </Text>
          <Box flexDirection="column" marginTop={0}>
            {currentBox.lines.map((line, index) => lineNode(line, currentBox, index))}
          </Box>
          <Box marginTop={1}>
            <Text color="gray">
              ←/→ or p/n: previous/next box · b: choose another log file · q: quit
            </Text>
          </Box>
        </Box>
      )}

      {loaded.warnings.length > 0 ? (
        <Box flexDirection="column" marginTop={1}>
          {loaded.warnings.slice(0, 6).map((warning, index) => (
            <Text key={index} color="yellow" wrap="wrap">
              ⚠ {warning}
            </Text>
          ))}
        </Box>
      ) : null}
    </Box>
  );
}
