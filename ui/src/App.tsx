import React, { useEffect, useRef, useState } from "react";
import { spawn, spawnSync, type ChildProcessWithoutNullStreams } from "node:child_process";
import { StringDecoder } from "node:string_decoder";
import fs from "node:fs";
import { Box, Text, useApp, useInput } from "ink";
import TextInput from "ink-text-input";
import { Banner } from "./components/Banner.js";
import { Progress } from "./components/Progress.js";
import { SummaryPanel } from "./components/SummaryPanel.js";
import { EngineError } from "./components/EngineError.js";
import { HistoryPanel } from "./components/HistoryPanel.js";
import { parseEngineEvent, type EngineEvent, type RunSummary } from "./lib/events.js";
import type { InspectHistory } from "./lib/inspect.js";
import {
  PROJECT_ROOT,
  cleanPathInput,
  displayPath,
  resolveComplaintPath,
  resolvePython,
} from "./lib/paths.js";

type Phase = "input" | "confirm" | "history" | "running" | "done" | "error";

interface AppProps {
  initialFile?: string;
}

interface InitialState {
  phase: Phase;
  inputValue: string;
  inputError: string;
  resolvedFile: string;
  pendingFile: string;
  confirmTotal: number;
  history: InspectHistory | null;
}

interface InspectResult {
  total?: number;
  already_logged?: boolean;
  file?: string;
  history?: InspectHistory | null;
}

function buildInitialState(initialFile?: string): InitialState {
  if (!initialFile) {
    return {
      phase: "input",
      inputValue: "",
      inputError: "",
      resolvedFile: "",
      pendingFile: "",
      confirmTotal: 0,
      history: null,
    };
  }
  const absolute = resolveComplaintPath(initialFile);
  if (!fs.existsSync(absolute) || !fs.statSync(absolute).isFile()) {
    return {
      phase: "input",
      inputValue: initialFile,
      inputError: `File not found: ${absolute}`,
      resolvedFile: "",
      pendingFile: "",
      confirmTotal: 0,
      history: null,
    };
  }
  const inspection = inspectFile(absolute);
  if (inspection.error || !inspection.result) {
    return {
      phase: "input",
      inputValue: initialFile,
      inputError: inspection.error ?? "Could not inspect the complaint file.",
      resolvedFile: "",
      pendingFile: "",
      confirmTotal: 0,
      history: null,
    };
  }
  if (inspection.result.already_logged) {
    return {
      phase: "confirm",
      inputValue: initialFile,
      inputError: "",
      resolvedFile: "",
      pendingFile: absolute,
      confirmTotal: inspection.result.total ?? 0,
      history: inspection.result.history ?? null,
    };
  }
  return {
    phase: "running",
    inputValue: initialFile,
    inputError: "",
    resolvedFile: absolute,
    pendingFile: "",
    confirmTotal: 0,
    history: null,
  };
}

function engineEnv(): NodeJS.ProcessEnv {
  return { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" };
}

function inspectFile(absolutePath: string): { result?: InspectResult; error?: string } {
  const python = resolvePython();
  const inspected = spawnSync(
    python,
    ["main.py", "--inspect", "--file", absolutePath],
    {
      cwd: PROJECT_ROOT,
      env: engineEnv(),
      encoding: "utf8",
      windowsHide: true,
    },
  );
  if (inspected.error) {
    return { error: `Could not start Python (${python}): ${inspected.error.message}` };
  }
  if (inspected.status !== 0) {
    const detail = (inspected.stderr || inspected.stdout || "").trim();
    return { error: detail || `Python inspection exited with code ${inspected.status}` };
  }
  try {
    const lines = inspected.stdout
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    const parsed = JSON.parse(lines[lines.length - 1] ?? "") as InspectResult;
    return { result: parsed };
  } catch {
    return { error: "Could not read the inspection result from Python." };
  }
}

export default function App({ initialFile }: AppProps) {
  const [initial] = useState<InitialState>(() => buildInitialState(initialFile));
  const [phase, setPhase] = useState<Phase>(initial.phase);
  const [inputValue, setInputValue] = useState(initial.inputValue);
  const [inputError, setInputError] = useState(initial.inputError);
  const [resolvedFile, setResolvedFile] = useState(initial.resolvedFile);
  const [pendingFile, setPendingFile] = useState(initial.pendingFile);
  const [confirmTotal, setConfirmTotal] = useState(initial.confirmTotal);
  const [history, setHistory] = useState<InspectHistory | null>(initial.history);
  const [resend, setResend] = useState(false);

  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [error, setError] = useState("");
  const [stderr, setStderr] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [processed, setProcessed] = useState(0);
  const [total, setTotal] = useState(0);
  const [status, setStatus] = useState("Launching Python engine...");

  const childRef = useRef<ChildProcessWithoutNullStreams | null>(null);
  const runTokenRef = useRef(0);
  const { exit } = useApp();

  const reset = () => {
    setPhase("input");
    setInputValue("");
    setInputError("");
    setResolvedFile("");
    setPendingFile("");
    setConfirmTotal(0);
    setHistory(null);
    setResend(false);
    setSummary(null);
    setError("");
    setStderr("");
    setWarnings([]);
    setProcessed(0);
    setTotal(0);
    setStatus("Launching Python engine...");
  };

  useInput((input, key) => {
    const lowered = input.toLowerCase();
    if (phase === "confirm") {
      if (lowered === "y") {
        setResend(true);
        setResolvedFile(pendingFile);
        setPendingFile("");
        setPhase("running");
        return;
      }
      if (lowered === "n") {
        setInputError("");
        setPhase("history");
        return;
      }
      if (key.escape || key.return) {
        setPendingFile("");
        setInputError("");
        setPhase("input");
      }
      return;
    }
    if (phase === "history") {
      if (key.return || key.escape) {
        setPendingFile("");
        setPhase("input");
        return;
      }
      if (lowered === "q") {
        exit();
      }
      return;
    }
    if (phase === "input" || phase === "running") {
      return;
    }
    if (lowered === "q" || key.escape) {
      exit();
      return;
    }
    if (lowered === "r") {
      reset();
    }
  });

  useEffect(() => {
    if (phase !== "running" || !resolvedFile) {
      return;
    }

    const runId = ++runTokenRef.current;
    const python = resolvePython();
    setSummary(null);
    setError("");
    setStderr("");
    setWarnings([]);
    setProcessed(0);
    setTotal(0);
    setStatus(
      resend
        ? "Resending all complaints in this file..."
        : "Launching Python engine...",
    );

    let child: ChildProcessWithoutNullStreams;
    try {
      const spawnArgs = ["-u", "main.py", "--events", "--file", resolvedFile];
      if (resend) {
        spawnArgs.push("--resend");
      }
      child = spawn(python, spawnArgs, {
        cwd: PROJECT_ROOT,
        env: engineEnv(),
        windowsHide: true,
      });
    } catch (spawnError) {
      setError(`Could not start Python (${python}): ${String(spawnError)}`);
      setPhase("error");
      return;
    }
    childRef.current = child;

    let closed = false;
    let settled = false;
    let doneReceived = false;
    let stdoutBuffer = "";
    let stderrBuffer = "";
    const decoder = new StringDecoder("utf8");

    const handleEvent = (event: EngineEvent) => {
      switch (event.event) {
        case "read":
          setTotal(event.total);
          setStatus(
            `Read ${event.total} complaint(s) from ${event.file}${event.resend ? " (resend all)" : ""}`,
          );
          break;
        case "start":
          setTotal(event.total);
          setStatus(
            event.total > 0
              ? `Classifying ${event.total} complaint(s) in one batch...`
              : "Preparing complaints...",
          );
          break;
        case "ai": {
          setProcessed((previous) => previous + 1);
          setStatus(
            `Classified ${event.index}/${event.total} · ${event.name || "Complaint"} → ${event.category}`,
          );
          break;
        }
        case "skip": {
          setProcessed((previous) => previous + 1);
          setStatus(
            `Skipped ${event.index}/${event.total} · ${event.name || "Complaint"} (${event.reason})`,
          );
          break;
        }
        case "digest_sending":
          setStatus(
            `Sending ${event.category} digest · ${event.count} complaint(s) → ${event.recipients.join(", ")}`,
          );
          break;
        case "digest_sent":
          setStatus(`Sent ${event.category} digest → ${event.recipients.join(", ")}`);
          break;
        case "digest_failed":
          setStatus(`Failed ${event.category} digest: ${event.error}`);
          break;
        case "warning":
          setWarnings((previous) => [...previous, event.message]);
          break;
        case "done":
          doneReceived = true;
          setSummary(event.summary);
          setStatus("Run complete.");
          break;
      }
    };

    const processStdout = (chunk: string) => {
      stdoutBuffer += chunk;
      let newlineIndex = stdoutBuffer.indexOf("\n");
      while (newlineIndex !== -1) {
        const line = stdoutBuffer.slice(0, newlineIndex).replace(/\r$/, "");
        stdoutBuffer = stdoutBuffer.slice(newlineIndex + 1);
        const event = parseEngineEvent(line);
        if (event) {
          handleEvent(event);
        }
        newlineIndex = stdoutBuffer.indexOf("\n");
      }
    };

    child.stdout.on("data", (data: Buffer) => {
      processStdout(decoder.write(data));
    });
    child.stderr.on("data", (data: Buffer) => {
      stderrBuffer += decoder.write(data);
      setStderr(stderrBuffer);
    });
    child.on("error", (spawnError) => {
      if (runId !== runTokenRef.current || settled) {
        return;
      }
      settled = true;
      closed = true;
      childRef.current = null;
      setError(`Could not start Python (${python}): ${spawnError.message}`);
      setPhase("error");
    });
    child.on("close", (code) => {
      if (runId !== runTokenRef.current || settled) {
        return;
      }
      settled = true;
      processStdout(decoder.end());
      if (stdoutBuffer.trim()) {
        const event = parseEngineEvent(stdoutBuffer);
        if (event) {
          handleEvent(event);
        }
        stdoutBuffer = "";
      }
      closed = true;
      childRef.current = null;
      if (doneReceived) {
        setPhase("done");
        return;
      }
      const detail = stderrBuffer.trim();
      setError(detail || `Python engine exited with code ${code} before finishing.`);
      setPhase("error");
    });

    return () => {
      if (!closed && childRef.current === child) {
        child.kill();
        childRef.current = null;
      }
    };
  }, [phase, resolvedFile, resend]);

  const handleSubmit = (value: string) => {
    const cleaned = cleanPathInput(value);
    if (!cleaned) {
      setInputError("Please paste the path to a complaint CSV.");
      return;
    }
    const absolute = resolveComplaintPath(cleaned);
    if (!fs.existsSync(absolute) || !fs.statSync(absolute).isFile()) {
      setInputError(`File not found: ${absolute}`);
      return;
    }

    const inspection = inspectFile(absolute);
    if (inspection.error || !inspection.result) {
      setInputError(inspection.error ?? "Could not inspect the complaint file.");
      return;
    }

    if (inspection.result.already_logged) {
      setPendingFile(absolute);
      setConfirmTotal(inspection.result.total ?? 0);
      setHistory(inspection.result.history ?? null);
      setInputError("");
      setPhase("confirm");
      return;
    }

    setInputError("");
    setResend(false);
    setResolvedFile(absolute);
    setPhase("running");
  };

  return (
    <Box flexDirection="column" paddingX={1}>
      <Banner />

      {phase === "input" ? (
        <Box borderStyle="round" borderColor="green" paddingX={2} flexDirection="column">
          <Text bold color="greenBright">
            Complaint file
          </Text>
          <Text color="gray">
            Paste a full path, or type one like complaints\complaint1.csv
          </Text>
          <Box marginTop={1}>
            <Text bold color="cyanBright">
              ❯{" "}
            </Text>
            <TextInput
              value={inputValue}
              onChange={(value) => {
                setInputValue(value);
                if (inputError) {
                  setInputError("");
                }
              }}
              onSubmit={handleSubmit}
              placeholder="complaints\\complaint1.csv"
            />
          </Box>
          {inputError ? (
            <Text color="red" wrap="wrap">
              ✖ {inputError}
            </Text>
          ) : null}
          <Box marginTop={1}>
            <Text color="gray">Press Enter to process · Ctrl+C to cancel</Text>
          </Box>
        </Box>
      ) : null}

      {phase === "confirm" ? (
        <Box borderStyle="round" borderColor="yellow" paddingX={2} flexDirection="column">
          <Text bold color="yellow">
            ⚠ This file was already processed
          </Text>
          <Text wrap="wrap">{pendingFile}</Text>
          <Box marginTop={1}>
            <Text bold>
              This file was already processed. Resend all {confirmTotal} complaints? (y/N)
            </Text>
          </Box>
          <Box marginTop={1}>
            <Text color="gray">
              Press <Text bold color="greenBright">y</Text> to send all complaints in this file again ·{" "}
              <Text bold color="red">n</Text> to see the earlier run details
            </Text>
          </Box>
        </Box>
      ) : null}

      {phase === "history" ? (
        <HistoryPanel
          file={pendingFile}
          total={confirmTotal}
          history={history}
        />
      ) : null}

      {phase !== "input" && phase !== "done" && phase !== "confirm" && warnings.length > 0 ? (
        <Box flexDirection="column" marginBottom={1}>
          {warnings.map((warning, index) => (
            <Text key={index} color="yellow" wrap="wrap">
              ⚠ {warning}
            </Text>
          ))}
        </Box>
      ) : null}

      {phase === "running" ? (
        <>
          {resend ? (
            <Text bold color="yellow">
              ↻ Resending all complaints in {displayPath(resolvedFile)} as fresh category digests
            </Text>
          ) : null}
          <Progress processed={processed} total={total} status={status} />
        </>
      ) : null}

      {phase === "done" && summary ? (
        <SummaryPanel summary={summary} warnings={warnings} />
      ) : null}

      {phase === "error" ? <EngineError message={error} stderr={stderr} /> : null}
    </Box>
  );
}
