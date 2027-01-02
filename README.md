# Slot

**Running several coding agents on one Mac? Slot makes their browsers, tests and builds take turns, so your Mac stays usable.**

| For you | Skip it |
|---|---|
| Two or more agents work on your Mac at once | You run one agent at a time |
| They open browsers, run tests or build | Your agents run in the cloud |
| Your Mac slows down when they do | You have memory to spare |

![How Slot works: green starts now, yellow edits first, red waits. Jobs share up to half the Mac and only an emergency closes one.](docs/how-slot-works.svg)

## The problem

Agents can't see each other. Each one opens its own browser and starts its own tests. Four agents testing one game took Chrome to 12.8 GB.

## What Slot does

1. **A job that fits starts right away.** New ones start until a quarter of your Mac's memory is in use. The rest is room to grow, because jobs get bigger after they start.
2. **A job that doesn't fit waits.** After a minute it may start anyway, as long as the total stays under three eighths.
3. **Slot closes a job only in an emergency:** the total passes half your Mac's memory, or it's over a quarter and macOS says memory is critical. The largest job goes. The rest keep running.
4. **The agent sees a light before it starts.** On yellow, it hears how long the wait would be, so it can edit files while the job waits in the background.
5. **The agent is told when a job was closed.** It hears that Slot closed the job, why, and that its code did not fail. The exit code is 75, so it never looks like a failed test.

6. **You hear about a job that heats up your Mac.** When one job keeps more than half the cores busy for five minutes, you get a Mac notification and its agent is told. Slot doesn't slow or stop it.

If Slot itself breaks, your job runs without it. When the program that opened a Playwright browser is gone, Slot tidies the leftover browser away.

## Set it up

Paste this to your coding agent. It asks you a few questions, picks a limit that fits your Mac, and shows you each change first.

```text
Set up Slot on this Mac. Read https://github.com/theshajha/slot/blob/main/SETUP.md and follow it. Ask me its questions first, and show me each change before you make it.
```

### Or do it by hand

You need a Mac with Apple's command line tools (`xcode-select --install`). Pick one way to install:

```bash
npm install -g @theshajha/slot
```

```bash
brew install theshajha/tap/slot
```

Without either, clone the repo. The `stable` branch only holds released versions.

```bash
git clone -b stable https://github.com/theshajha/slot ~/.slot && mkdir -p ~/.local/bin && ln -s ~/.slot/slot.py ~/.local/bin/slot && ln -s ~/.slot/slot-chrome ~/.local/bin/slot-chrome
```

Put Slot in front of the Chromium browsers Playwright downloaded:

```bash
slot install
```

This renames each browser file and puts a small script in its place. It also adds a LaunchAgent that does the same for new versions. The browsers start a copy of Slot in `~/.local/share/slot`, so they keep working when you update or move Slot. `slot uninstall` puts everything back. Run it before you remove Slot.

To update, run `npm update -g @theshajha/slot`, `brew upgrade slot` or `git -C ~/.slot pull`. Coming from 0.2.0 or older, also run `slot install` once.

Start other heavy work through Slot:

```bash
slot run -- npm test
```

### Show Claude Code the light

Add this to `~/.claude/settings.json`. Claude sees the light when it changes, and gets the real reason when Slot closes its browser. (Playwright only says "browser has been closed", which looks like a bug.)

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [{ "type": "command", "command": "slot hook" }] }
    ],
    "PostToolUse": [
      { "matcher": "Bash|Edit|Write|mcp__playwright__.*", "hooks": [{ "type": "command", "command": "slot hook" }] }
    ],
    "PostToolUseFailure": [
      { "matcher": "Bash|Edit|Write|mcp__playwright__.*", "hooks": [{ "type": "command", "command": "slot hook" }] }
    ]
  }
}
```

It stays quiet in folders that never use Slot, and says nothing while the light is green.

I gave the same small job to eight Claude runs while the Mac was busy: run a test, fix three typos. The four that saw the light had the typos fixed in 7 seconds or less. The four that didn't took 53 to 56, because they sat waiting for the test. The whole job took about as long either way.

With any other agent, add this to its instructions: "Run `slot light` before a browser, test or build. If one stops for no clear reason, run `slot why`."

## One agent with many helpers

A swarm works the same way as several agents. Each helper starts its own browser, tests and builds, and all of them share one line. With the hooks above, every Claude Code helper hears when the light changes or a job was closed.

Start the agent itself as you always do. Slot is for the heavy jobs it starts. If you do type `slot run -- claude`, Slot gives the agent no turn of its own, so its jobs still line up one by one.

## In a project

Add Slot to the project, so everyone who runs the tests takes turns:

```bash
npm install -D @theshajha/slot
```

```json
"scripts": { "test": "slot run -- vitest" }
```

On Linux, in Docker and on GitHub Actions, `slot run` just runs the command. It hasn't been tested on Windows.

## Commands

| Command | What it does |
|---|---|
| `slot run -- CMD` | Runs a command when there is room |
| `slot light` | Says green, yellow or red, and how long a new job would wait |
| `slot status` | Shows what is running, how many cores and how much memory each job uses, what is waiting and how the last day went |
| `slot limit`, `slot limit 12` | Shows or sets the most memory heavy jobs may use, in GB |
| `slot why` | Shows what Slot closed here in the last hour, and what to do |
| `slot install`, `slot uninstall` | Adds or removes Slot from Playwright's browsers |

Half is the default. `slot limit 12` sets the most to 12 GB, and `slot limit default` goes back to half. New jobs always line up at half of that number. `SLOT_GB` does the same for one command.

## Who goes first

First come, first served, for every agent and every kind of job. There are no priorities to set.

- Slot remembers how much memory each job needed the last five times, so it knows what will fit.
- That memory stays reserved until the job ends, because slow jobs reach their full size late.
- After a minute in line, a job may go ahead of a bigger one that still doesn't fit. Once the bigger one has waited three minutes, nobody passes it.
- A job bigger than the limit for new jobs runs when nothing else does. If it alone needs more than all jobs may share, Slot closes it and names the limit that would fit.
- Nothing new starts while macOS says memory is critical.

## If your Mac gets hot

Run `slot status`. It shows how many cores each job uses and for how long, such as `13 of 14 cores, 1604 MB, 25 min`. To cool things down, give that job fewer threads or workers.

Slot tells you once for each job. To turn off the Mac notification, set `SLOT_NOTIFY=0` where your agent starts. The agent still hears about it.

## If the limit is too low

Slot counts the time jobs waited while your Mac had memory to spare. Past ten minutes in a week, `slot status` suggests a higher limit, and Slot tells your agent to ask you. It never changes the limit by itself.

## What it can't do

- It works on macOS only.
- It limits memory, not the processor. It names a job that keeps most cores busy, but it doesn't hold that job back, and the light stays green.
- It looks at one job at a time. Several jobs that share the cores between them can heat up your Mac without a notification.
- It covers Chromium. Playwright's Firefox and WebKit start without it.
- It sees only what starts through it. Your own Chrome and your editor don't count. For a tool that asks for a browser path, give it the path that `command -v slot-chrome` prints.
- It checks memory about once a second. A job that grows by gigabytes in that second will pass the ceiling before Slot closes it.
- The wait is a guess from how long each job took before. A job it has never seen counts as a minute.
- If a browser finds no room for almost three minutes, or a command for 30, Slot gives up and tells the agent to try later.

## Tests

```bash
/usr/bin/python3 -m unittest discover tests
```

```bash
/usr/bin/python3 tests/stress.py --runaway
```

The stress test has six pretend agents run 30 jobs with 2 GB to share, plus one job that grows to 3 GB. Only that one should be closed.

## Private by design

Slot sends nothing anywhere. It keeps a small log of what ran in `~/.local/state/slot`, which only you can read. The log leaves out command options and values, because those can hold passwords. Delete that folder any time.

## Versions

[CHANGELOG.md](CHANGELOG.md) says what changed. `slot --version` says which one you have.

## Help out

Bug reports and fixes are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md).

[MIT licence](LICENSE)
