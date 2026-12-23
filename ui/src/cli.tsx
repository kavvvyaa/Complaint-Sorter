#!/usr/bin/env node
import React from "react";
import { render } from "ink";
import App from "./App.js";
import LogsApp from "./LogsApp.js";

interface ParsedArgs {
  mode: "start" | "logs";
  file?: string;
}

function parseArgs(argv: string[]): ParsedArgs {
  const args = [...argv];
  let mode: "start" | "logs" = "start";
  if (args[0] === "logs" || args[0] === "start") {
    mode = args.shift() as "start" | "logs";
  }
  let file: string | undefined;
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index];
    if ((arg === "--file" || arg === "-f") && index + 1 < args.length) {
      file = args[index + 1];
      index += 1;
    } else if (!arg.startsWith("-") && file === undefined) {
      file = arg;
    }
  }
  return { mode, file };
}

const parsed = parseArgs(process.argv.slice(2));

if (parsed.mode === "logs") {
  render(<LogsApp initialFile={parsed.file} />);
} else {
  render(<App initialFile={parsed.file} />);
}
