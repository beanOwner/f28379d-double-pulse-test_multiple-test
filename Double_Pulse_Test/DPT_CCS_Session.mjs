// DPT_CCS_Session.mjs
//
// CCS Scripting session script for the Double Pulse Test GUI (dpt_gui.py).
// Started by the GUI as:
//
//   node.exe <ccs>/scripting/launcher.mjs DPT_CCS_Session.mjs
//            --mode validate|run --ccs-root <ccs> --ccxml <file.ccxml>
//            [--program <file.out>]
//
// Modes
//   validate : connect to the F28379D CPU1, print DPT_GUI_VALIDATED, disconnect.
//   run      : connect, load the .out, start the CPU without waiting for a halt,
//              print DPT_GUI_READY, then wait. When the GUI sends a newline
//              (Stop / Restart) or closes stdin, halt + reset the target,
//              disconnect, and exit.
//
// Exit code 0 = success, 1 = failure (the GUI shows the printed error).

import { createRequire } from "node:module";
import path from "node:path";
import fs from "node:fs";

const SCRIPTING_TIMEOUT_MS = 60000; // per debugger operation
const CORE_PATTERN = /CPU1/i;       // F28379D: use C28x CPU1, not CPU2/CLA

// ---------------------------------------------------------------- arguments
function readArgs(argv) {
    const args = {};
    for (let i = 0; i < argv.length; i++) {
        const key = argv[i];
        if (key.startsWith("--") && i + 1 < argv.length) {
            args[key.slice(2)] = argv[i + 1];
            i++;
        }
    }
    return args;
}

function toCcsPath(p) {
    // CCS accepts absolute paths; forward slashes avoid escaping problems.
    return path.resolve(p).replace(/\\/g, "/");
}

// ------------------------------------------------------- scripting bootstrap
function getInitScripting(ccsRoot) {
    // launcher.mjs normally provides initScripting as a global.
    if (typeof globalThis.initScripting === "function") {
        return globalThis.initScripting;
    }
    // Fallback: load the scripting module from the CCS installation.
    if (ccsRoot) {
        const modulePath = path.join(ccsRoot, "scripting", "node_modules", "scripting");
        if (fs.existsSync(modulePath)) {
            const require = createRequire(import.meta.url);
            const scripting = require(modulePath);
            if (typeof scripting.initScripting === "function") {
                return scripting.initScripting;
            }
        }
    }
    throw new Error(
        "initScripting is not available. Start this script through " +
        "<ccs>/scripting/launcher.mjs (the GUI does this automatically)."
    );
}

// --------------------------------------------------------------- helpers
function openCpu1Session(ds, ccxml) {
    const { cores } = ds.configure(ccxml);
    console.log(`Configured cores: ${cores.join(", ") || "(none)"}`);
    if (!cores.length) {
        throw new Error("The .ccxml file does not define any debuggable core.");
    }
    const cpu1 = cores.find((name) => CORE_PATTERN.test(name));
    const coreName = cpu1 ?? cores[0];
    if (!cpu1) {
        console.log(`Warning: no core matching ${CORE_PATTERN}; using ${coreName}`);
    }
    console.log(`Opening session: ${coreName}`);
    return ds.openSession(coreName);
}

function waitForStopRequest() {
    // Resolves when the GUI writes a line or closes our stdin.
    return new Promise((resolve) => {
        let done = false;
        const finish = (why) => {
            if (!done) {
                done = true;
                resolve(why);
            }
        };
        process.stdin.setEncoding("utf8");
        process.stdin.on("data", (chunk) => {
            if (chunk.includes("\n")) finish("stop requested");
        });
        process.stdin.on("end", () => finish("stdin closed"));
        process.stdin.on("error", () => finish("stdin error"));
        process.stdin.resume();
    });
}

function safeStopTarget(session) {
    // Halt the CPU and reset it so the PWM outputs return to a safe state.
    try {
        if (!session.target.isHalted()) {
            session.target.halt();
            console.log("Target halted.");
        }
    } catch (err) {
        console.log(`Warning: halt failed: ${err.message ?? err}`);
    }
    try {
        session.target.reset();
        console.log("Target reset.");
    } catch (err) {
        console.log(`Warning: reset failed: ${err.message ?? err}`);
    }
}

function closeAll(ds, session) {
    try {
        if (session && session.target.isConnected()) session.target.disconnect();
    } catch (err) {
        console.log(`Warning: disconnect failed: ${err.message ?? err}`);
    }
    try {
        ds?.shutdown();
    } catch (err) {
        console.log(`Warning: shutdown failed: ${err.message ?? err}`);
    }
}

// ------------------------------------------------------------------ main
async function main() {
    const args = readArgs(process.argv.slice(2));
    const mode = args.mode;
    if (mode !== "validate" && mode !== "run") {
        throw new Error(`--mode must be 'validate' or 'run' (got '${mode}').`);
    }
    if (!args.ccxml || !fs.existsSync(args.ccxml)) {
        throw new Error(`Target configuration not found: ${args.ccxml}`);
    }
    if (mode === "run" && (!args.program || !fs.existsSync(args.program))) {
        throw new Error(`Program file not found: ${args.program}`);
    }

    const initScripting = getInitScripting(args["ccs-root"]);
    let ds = null;
    let session = null;

    try {
        ds = initScripting();
        ds.setScriptingTimeout(SCRIPTING_TIMEOUT_MS);

        session = openCpu1Session(ds, toCcsPath(args.ccxml));
        session.target.connect();
        console.log("Connected to target.");

        if (mode === "validate") {
            console.log("DPT_GUI_VALIDATED");
            return;
        }

        // ----- run mode
        const program = toCcsPath(args.program);
        console.log(`Loading program: ${program}`);
        session.memory.loadProgram(program);
        console.log("Program loaded.");

        // run(false): start the CPU and return immediately. The DPT firmware
        // never halts on its own, so a blocking run() would hang forever.
        session.target.run(false);
        console.log("DPT_GUI_READY");

        const reason = await waitForStopRequest();
        console.log(`Stopping session (${reason})...`);
        safeStopTarget(session);
    } finally {
        closeAll(ds, session);
    }
}

main()
    .then(() => {
        process.exitCode = 0;
    })
    .catch((err) => {
        console.error(`DPT_GUI_ERROR: ${err?.message ?? err}`);
        process.exitCode = 1;
    });
