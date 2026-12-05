<!-- gk-languages source=zh -->
[中文](README.md) · **English**
<!-- /gk-languages -->

<!-- gk-translation source=roadbook/README.md rev=26e6aed72fb4 -->
# roadbook 路书

A skill for AI assistants: one project, one handbook, one web page file. The AI walks you through "who is this for, where do they get stuck, what do they need, how do we do it, and how far along are we", and writes it down. You read, decide, and comment.

A roadbook is the booklet used in rally racing: it shows the route, where you are, and what comes next. You are the driver; the AI is the co-driver reading the roadbook.

> **Language note**: the page UI and the script output are available in Chinese and English (speak English to your AI and it creates an English project). The instructions the AI reads are in Chinese only, and what you write yourself is never translated. The screenshots below show the Chinese UI.

![Overview: the blueprint on the left, the plan on the right, the next step below](assets/readme/overview.png)

## Who it is for

People who make things, or get a moderately complex thing done, with an AI's help. No engineering background needed:

- **Creating**: picture books, podcasts, courses, short-video scripts, or small tools and small apps.
- **Getting things done**: handling a batch of tasks (say, the issues for one release), or organizing an event or a trip.

Chatting alone already gets a lot done with an AI. But when something needs design, planning and several rounds of revision, the conversation drifts, and a new session does not remember what came before. Roadbook keeps all of that in one file so you can pick up where you left off.

## Just enough

Roadbook is not required, and using it does not automatically make things better.

| The job looks like this | Use |
|---|---|
| One-off, small, or just trying something out | Plain chat, or existing tools and skills. Most things stop here |
| Needs design, planning and several rounds of revision; things got tangled, or you will come back to it in a few days | Roadbook |
| Medium or large project, several people working together | A more professional project management tool |

You can also choose how thorough roadbook itself is. Tell the AI "keep it simple" and it keeps only the why, the things to do and the plan; say "skip this part" and it stops asking about that part.

## What it looks like

The handbook is an HTML file. Double-click to open it in a browser. It has nine tabs:

- **Overview**: which period you are in, whether the blueprint is in place, how far the plan has come, and the next step.
- **Why · Users · Needs · Design · Works**: what the project is right now. Needs grow out of where people get stuck, then lead to the design and the things that get made.
- **Plan**: phases, iterations and items; each item has "what counts as done" and a result.
- **Sessions**: what was decided, what was done and what is still open in each conversation, searchable across sessions.
- **Help me add**: fill in a form on the page to produce a request slip, then copy it to the AI.

![Users tab: personas, journeys, scenarios](assets/readme/users.png)

![Plan tab: phases, iterations and items, with due dates, owners and "waiting"](assets/readme/plan.png)

## Install

You need an AI assistant that supports skills (for example Claude Code) and Python 3.8 or later (standard library only, nothing else to install).

Put this repository into the assistant's skills directory, in a folder named `roadbook`. With Claude Code:

```bash
git clone https://github.com/eiga25/roadbook.git ~/.claude/skills/roadbook
```

If GitHub is hard to reach from where you are, use the mirror on Gitee (same content):

```bash
git clone https://gitee.com/eiga25/roadbook.git ~/.claude/skills/roadbook
```

For web-based assistants: zip the repository and upload it as a skill.

Opening the handbook page does not need Python; only the AI needs it when writing the file.

## Use

Tell the AI in one sentence what you want to do, in Chinese or in English:

> 我想做个睡前绘本小工具，说一句话就能出一本。
> (I want to make a bedtime picture-book tool that produces a book from one sentence.)

> 下个月想带爸妈和孩子去趟云南，帮我安排一下。
> (Next month I want to take my parents and kids to Yunnan. Help me plan it.)

The AI creates the handbook, opens it for you, and then asks one question at a time. It shows you a draft and writes it in only after you agree. Each time you come back, it reads the handbook before speaking and tells you where you are and what to do next.

To see filled-in handbooks, double-click the four examples in `examples/`:

| Example | Kind |
|---|---|
| `bedtime-picturebook.html` | Creating: content |
| `podcast-notes.html` | Creating: small tool |
| `family-trip.html` | Getting things done: event or trip |
| `issue-batch.html` | Getting things done: a batch of tasks |
| `bedtime-picturebook.en.html` | English UI: creating |
| `family-trip.en.html` | English UI: getting things done |

## How it works

- **One file per project**: a fixed page shell plus a block of data. You can send it to someone else to read, or put it in git.
- **Only the AI writes the file**: writes go through the script `scripts/rb.py`, which checks the whole file first and changes nothing if the check fails.
- **The page refreshes itself**: when the AI changes the file, an open page catches up within two or three seconds, keeping your filters and expanded sections as they were.
- **Your ideas go back through a request slip**: you cannot edit content on the page. You fill in a form, the page produces a request slip, and you copy it to the AI. Once the AI has handled an item, it disappears from the slip and moves into the history.
- **Session summaries**: the AI does not remember the previous conversation, so as it works it records decisions, what was done and open questions on the Sessions tab, and reads them first next time.
- **Navigation, not nagging**: each time, the AI works out which parts are empty, what does not line up and what is due soon, and makes one suggestion only. If you say no, it does not bring it up again.

## Layout

```
SKILL.md            Skill entry point: the AI reads it every time
references/         Details the AI reads only when needed (project kinds, interview, fields, page ...)
scripts/rb.py       Maintenance script: create, check, write, upgrade the page
assets/shell.html   Page shell
examples/           Four filled-in examples
```

Design trade-offs are written up in `references/design.md`.

## Origins and limits

The ideas come from product design and management, project management, software engineering and agile development. They are not copied wholesale: only the most essential steps are kept, in a simplified, practical form suited to people working with an AI. The AI drafts and maintains; the person reads and decides.

It is a simplified approach, not a replacement for professional tools. What it cannot do today:

- **No direct editing on the page.** To change something, fill in a form and hand the request slip to the AI.
- **No multi-person collaboration on the same project.** Git can help indirectly, but the handbook is a single file, so several people editing at once will easily conflict.
- **The instructions for the AI are Chinese only.** The page UI and the script output come in Chinese and English; what you write yourself is not translated.
- When the project grows or more people join, move to a professional project management tool.

## License

[MIT](LICENSE)
