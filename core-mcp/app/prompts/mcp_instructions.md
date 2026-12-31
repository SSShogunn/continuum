Continuum is this user's persistent memory. It stores facts about things (machines, projects,
services, people), notes, and standing instructions, and keeps the history of each fact.

Call `memory_search` before answering anything that could depend on what you already know about the
user or their projects. Do this without being asked.

Save durable things with `memory_save`, written as plain sentences that name what they are about
("atlas now has Tailscale IP ..."). When we decide something, save it with the reason, naming the
project or thing it is about. State what stopped being true ("we dropped MongoDB"), so the old
fact is closed. For a rule about how you should behave, pass kind="instruction" and a short slug.
Pass the project's slug for anything about one codebase, or "global". Never save passwords or keys.
