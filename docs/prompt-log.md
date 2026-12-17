//first prompt
Write all posible Non-functional Requirements with this structure
For each NFR:
* Give it an ID.
* Write its description.
* Define its measurable target.
* Explain how you will verify or measure it.
Don't use vague statements such as "the system should be fast" or "the system should be secure."
Use measurable conditions wherever possible.
use this as an example:
NFR-1: Correctness	 [Requirement] Prevent duplicate charges and negative balances		[Measurable target] Zero double charges and zero negative balances in duplicate and concurrency tests

//second prompt
You are a software architect. We are building PayLink, a bill-payment backend
like Fawry, where customers pay electricity, water, mobile and internet bills
from a wallet. I attached the project brief and our requirements.

Please write the design pack as PlantUML files, one file per diagram:
1. Use-case diagram
2. Domain class diagram
3. Sequence diagram for paying a bill
4. Sequence diagram for refunding a failed payment
5. State diagram of the payment
6. ER diagram of the database (at least 10 tables)

Rules:
- Use only the payment states and transitions from the brief.
- A payment in Unknown is never refunded automatically.
- The wallet has no balance field; balances come from ledger entries.
- Money uses exact decimals, never float.
- All diagrams must use the same names and states.

//third prompt (wrong)
Create UML diagrams for a Bill Payment System. Include a Use Case Diagram, Class Diagram, and ER Diagram. Show the main users, system functions, classes, and database relationships.
the problems was:I didn't provide enough details about the system requirements. I only asked for the main UML diagrams without explaining the payment process, business rules, or relationships between the system components.
Because of that, the AI had to make some assumptions, which could lead to incorrect relationships and missing details in the diagrams. so i reviewed them and changed the prompt

// fourth prompt (wrong)
Write user stories for all the functional requirements of the PayLink system. Include acceptance criteria and priorities for each story.
the problem was:The prompt didn't explain that all user stories must follow the payment life cycle in Section 2.5. As a result, the AI wrote an incorrect refund scenario where a Completed payment could become Refunded.
How I improved the prompt:I added a constraint asking the AI to follow the payment life cycle and identify any conflicts between the requirements instead of making assumptions.

//fifth prompt 
Rewrite Scenario 2 of US-28. Make sure that when the admin approves a refund, the money is added to the customer's wallet, the refund request is marked as Approved, and the customer is notified. The payment status must remain Completed.
Use Given/When/Then format.

## Member 3 prompt log (fees, notifications, RabbitMQ, pipeline, migrations)

| Date | Author | Stage | Tool and model | Prompt | Summary of answer | Verdict and why |
|---|---|---|---|---|---|---|
| 2026-12-17 | Member 3 | Fees (Strategy pattern) | Claude | "Implement FixedFee, PercentageFee and TieredFee fee strategies for electricity/water, mobile and internet, with all business numbers in config and money as Decimal." | Generated the three strategy classes and the fee/commission service; wrote whole-number amounts as `Decimal("200")`. | Partly accepted: `ruff` rejected `Decimal("200")` with FURB157. Changed whole numbers to `Decimal(200)`. Kept Decimal everywhere so money is never float. |
| 2026-12-17 | Member 3 | Notifications (Observer pattern) | Claude | "Write SMS and Push notification providers with 1 attempt plus 3 retries, status 'undelivered' after that, and make sure a notification failure never stops the payment." | Generated `template.py`, `service.py` and tests, but the import line named a module that did not match the file I created (`template.py`). Pytest failed at import. | Fixed the import to `from app.notifications import template`; the 6 tests then passed. Lesson: the import name must match the real file name exactly. |
| 2026-12-17 | Member 3 | RabbitMQ / message broker | Claude | "Publish payment events to RabbitMQ and consume them in the background in FastAPI, reconnecting if the connection drops." | First suggested aio-pika, the async client, with an asyncio consumer. | Rejected aio-pika and chose pika because it is simpler to run in a background thread and easier to explain line by line. Verified "SMS to sara" and "Push to sara" log lines in Docker. |
| 2026-12-17 | Member 3 | CI/CD pipeline | Claude | "Create a GitHub Actions workflow: ruff, pytest with `--cov=app --cov-fail-under=70`, docker build, and a deploy job on main that tags the previous image, rebuilds, health-checks /health and rolls back on failure." | Wrote the workflow with the coverage gate, but `requirements.txt` did not include `pytest-cov`. It worked on my laptop only because pytest-cov was already installed there, so the first CI run failed. | Added `pytest-cov` to `requirements.txt`; the pipeline passed with 79% coverage. Lesson: CI installs only what is listed in requirements.txt. |
| 2026-12-17 | Member 3 | Migrations (SQL runner) | Claude | "Write `app/migrate.py` to apply every `.sql` file in `migrations/` once, track them in `schema_migrations`, and call it from the FastAPI lifespan." | While pasting, the `app/main.py` code ended up inside `app/migrate.py`, so `ruff` reported "Module app.migrate imports itself". | Restored `app/migrate.py` to only the migration runner and kept the lifespan call in `app/main.py`. Ruff is clean and the 10 tests pass. |
