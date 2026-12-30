# Domain Pack template

A Domain Pack is domain knowledge only. Behaviour (modes, learning loop, feedback, memory, assessment) comes
from the Mentor Core and stays the same in every bot.

| File | Contents |
|---|---|
| `domain.toml` | Name, greeting, **competency map** (ids, descriptions, dependencies), optional scenarios |
| `overview.md` | Definition, scope, responsibilities, professional standards, expected outcomes |
| `knowledge.md` | Theories, concepts, methods, frameworks, tools, terminology |
| `best_practices.md` | Established approaches and when they apply |
| `mistakes.md` | Beginner and advanced mistakes, misconceptions and their consequences |
| `gold_standards.md` | Reference examples, annotated. Label invented examples as illustrations |
| `practice.md` | Exercises, cases and simulations, with difficulty and target competency id |
| `rubrics.md` | Observable indicators per competency and level (1-5) |
| `roadmap.md` | Learning sequence, prerequisites, milestones |
| `sources.md` | Books, papers, courses. Say which claims are research, convention or opinion |
| `tools.py` | Optional. Domain abilities, e.g. analysing audio. See `mentor/domain.py: DomainTools` and `domains/public_speaking/tools.py` |

Every `.md` file is optional, and a missing one is skipped. All of them go into the system prompt, so keep
the pack dense: roughly 2-4k words in total.
