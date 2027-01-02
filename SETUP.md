# Set up Slot with your agent

**You, the person:** paste this to your coding agent.

> Set up Slot on this Mac. Read https://github.com/theshajha/slot/blob/main/SETUP.md and follow it. Ask me its questions first, and show me each change before you make it.

Everything below is for the agent.

---

## What you are setting up

Slot makes browsers, tests and builds from several coding agents take turns, so they don't use up this Mac's memory. The person you work for should end up with a limit that fits their Mac, and without surprises.

**Rules**

- Ask before you change anything. Show the exact lines you want to add to a file.
- Never use `sudo`. Slot doesn't need it.
- Add to settings files. Never replace what is already there. First copy the old file next to it with the date and time in its name, such as `settings.json.2027-01-04-0930`.
- If Slot's lines or hooks are already in a file, update them. Don't add them twice.
- If they say "use the defaults", skip the questions and take every default below.
- If a step fails, stop and show them the error.

## 1. Look first

These only read. Run them and keep the answers for later. If a folder isn't there, the command says so. That's an answer, so carry on.

```bash
sysctl -n hw.memsize                          # memory in bytes. Divide by 1073741824 for GB
/usr/bin/python3 --version                    # must work. If not, they need: xcode-select --install
command -v slot; ls ~/.slot ~/.local/bin/slot  # is Slot here already?
command -v npm brew                           # ways to install it
ls ~/Library/Caches/ms-playwright             # Playwright's browsers, if they use them
```

Also look in the project you are in for its test and build commands, for example in `package.json`, `Makefile` or `pyproject.toml`.

If this isn't a Mac, stop. Slot works on macOS only.

## 2. Ask four questions

Ask them together if you can show choices, otherwise one at a time. Put the default first.

**1. What else runs on this Mac while your agents work?**

| Answer | Most memory for heavy jobs |
|---|---|
| Normal apps: editor, browser, chat (default) | Half of the Mac |
| Something big too: video editing, virtual machines, Docker, local AI models | A third |
| Hardly anything. This Mac is mostly for agents | Two thirds |

Tell them the number in GB for their Mac. Round it to a whole number. Explain it in one line, with their numbers: "Heavy jobs can use up to **[limit]** GB. New ones wait in line once **[half of that]** GB is in use, because running jobs keep growing."

**2. Which commands are heavy here?** Show the test and build commands you found. Default: all of them. Leave out quick ones such as formatting, and leave out servers that keep running, because they would hold their place in line all day.

**3. Do your agents open browsers with Playwright?** Default: yes if you found its folder in step 1. Tell them what `slot install` changes: it renames each Playwright browser file, puts a small script in its place, keeps a copy of Slot in `~/.local/share/slot` for those scripts, and adds a LaunchAgent (`~/Library/LaunchAgents/slot.watch.plist`) that does the same for new browser versions. `slot uninstall` undoes all of it.

**4. May I tell your agents about Slot?** Default: yes. That adds a few lines to their instructions, and for Claude Code also three hooks. Ask if it should be for every project or only this one. Default: every project.

## 3. Install

Show them the command first, then run it. Use the first one that fits:

1. Slot is here already: update it the way it was installed, with `npm update -g @theshajha/slot`, `brew upgrade slot` or `git -C ~/.slot pull`. If browsers were already set up, run `slot install` again after it.
2. They have npm: `npm install -g @theshajha/slot`
3. They have Homebrew: `brew install theshajha/tap/slot`
4. Neither:

```bash
git clone -b stable https://github.com/theshajha/slot ~/.slot
mkdir -p ~/.local/bin
ln -sf ~/.slot/slot.py ~/.local/bin/slot
ln -sf ~/.slot/slot-chrome ~/.local/bin/slot-chrome
```

If npm asks for `sudo`, use Homebrew or the clone.

Check it with `slot --version`. After a clone, plain `slot` may not be found. Then offer to add this line to `~/.zshrc`: `export PATH="$HOME/.local/bin:$PATH"`. If they say no, write `~/.local/bin/slot` everywhere below, also in the instructions and hooks you add.

## 4. Apply the answers

**Limit.** For half, run `slot limit default`. For anything else, put the number from question 1 in place of `GB`:

```bash
slot limit GB
```

**Browsers.** Only if they said yes to question 3:

```bash
slot install
```

**Instructions.** Only if they said yes to question 4. Add this to the file their agent reads. For Claude Code that is `~/.claude/CLAUDE.md` for every project, or `CLAUDE.local.md` in the project for one, so teammates without Slot don't get it. Codex and others read `AGENTS.md`. For one project, use its real commands from question 2. For every project, keep the general wording.

```markdown
## Heavy jobs take turns on this Mac

- Start tests and builds through Slot: put `slot run --` in front, such as `slot run -- npm test`. Leave out quick commands and servers that keep running. This goes for every helper agent too, so pass it on.
- Waiting in line is normal. Edit files meanwhile, or start the job in the background.
- Exit code 75 means Slot stopped or didn't start the job. The code did not fail. Run `slot why`, then try again.
- Never change `slot limit` without asking me.
```

**Claude Code hooks.** Only if they use Claude Code and said yes to question 4. The three hooks are in [the README](https://raw.githubusercontent.com/theshajha/slot/stable/README.md) under "Show Claude Code the light". For every project they go in `~/.claude/settings.json`, for one project in its `.claude/settings.local.json`, which git should ignore. If an event such as `PostToolUse` already has hooks, add Slot's to that list.

## 5. Check that it works

```bash
slot run -- echo "Slot works"
slot light
slot status
```

The first line must print "Slot works". On a quiet Mac the light is green. If you added hooks, check that the settings file is still valid JSON: `/usr/bin/python3 -m json.tool FILE`. New hooks work from the next Claude Code session, so ask them to start one.

## 6. Tell them what you did

Keep it short:

- the limit in GB, and when new jobs start to wait
- the files you changed, and where the old copies are
- that Slot tells their agent if the limit turns out too low
- that they get a Mac notification when one job keeps more than half the cores busy for five minutes
- how to change it (`slot limit` with a number of GB, or `slot limit default`) and how to see it (`slot status`)
- how to remove everything: `slot uninstall`, take out the lines you added, then `npm uninstall -g @theshajha/slot` or `brew uninstall slot`. After a clone, delete `~/.slot`, `~/.local/bin/slot` and `~/.local/bin/slot-chrome`. Slot's log is in `~/.local/state/slot`
