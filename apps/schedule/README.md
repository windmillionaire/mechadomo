# Schedule

A low-friction, day-bucket Personal Toolbox web app for turning messy obligations, homework, errands, and things you actually want to do into a realistic multi-day plan.

## Features

- **Rolling Multi-Day Horizon ("Today & Next Few Days"):** Plan Today, the next 3 days, 5 days, or a full week — built to work equally well for wide-open vacation/break days and structured school/work weeks.
- **4-Step Guided Planning Flow:** Pick your horizon & usable hours per day, dump everything on your plate (AI extracts tasks, time estimates, and split suggestions for big/vague items), sanity-check total load against realistic buffered time, and tweak a draft schedule before locking it in.
- **Day-Buckets + Capacity Bars (No Brittle Hourly Tetris):** Keep tasks in clean day lists with optional loose slots (`Morning`, `Afternoon`, `Evening`, `Anytime`), clear Must / Should / Want tiers, and live capacity meters with built-in buffer room.
- **Phone-First `Today` + Laptop `Days` Board:** One-tap quick-add, `→ Tomorrow`, `Move…`, and `↑ / ↓` reorder on mobile; drag-and-drop between days and Backlog on desktop.
- **Guilt-Free Rollover:** Unfinished items from earlier days collect in a calm carryover strip (`Today`, `Tomorrow`, `Backlog`, `Drop`, or ask the AI Advisor to rebalance) and quietly flag chronically postponed tasks to break into smaller steps.
- **AI Schedule Advisor:** Resizable split-pane sidebar with 1-click `schedule-proposal` cards to add tasks, break down big projects, rebalance overstuffed days, or adjust daily capacity.
- **Offline-Capable PWA:** Caches your schedule and queues quick check-offs/new tasks in IndexedDB when offline or while a sleeping host VM wakes up.

## Local Development

```bash
./setup.sh test --app schedule --json
```
