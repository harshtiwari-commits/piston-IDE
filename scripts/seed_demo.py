"""Use from backend:  python -m scripts.seed_demo"""

import asyncio
from app.core.database import SessionLocal, init_db
from app.services import admin as svc


async def main() -> None:
    await init_db()
    async with SessionLocal() as session:
        event = await svc.create_event(session, "Demo Event")
        batch = await svc.create_batch(session, event.id, 1, "Batch 1")
        problem = await svc.create_problem(
            session,
            {
                "title": "Sum of evens",
                "statement": "Read integers from stdin, print the sum of the even ones.",
                "type": "programming",
                "points": 100,
                "languages": ["python", "cpp", "java"],
                "starter_code": [
                    {"language": "python", "source": "# read stdin, print sum of evens\n"},
                    {"language": "cpp", "source": "// read stdin, print sum of evens\n"},
                    {"language": "java", "source": "// class Main here\n"},
                ],
                "test_cases": [
                    {"input": "1 2 3 4", "expected_output": "6", "is_public": True},
                    {"input": "7 9 11", "expected_output": "0", "is_public": True},
                    {"input": "10 20 30", "expected_output": "60", "is_public": False},
                ],
            },
        )
        team = await svc.create_team(
            session,
            {"event_id": event.id, "team_code": "TEAM-01", "name": "Demo", "batch_id": batch.id},
        )
        print(f"event={event.id} batch={batch.id} team={team.id} problem={problem.id}")
        for n in (1, 2, 3):
            station, code = await svc.create_station(session, team.id, n, problem.id)
            print(f"STATION-{n:02d} id={station.id} code={code}")
        print("Open the round via the admin API, then sign in at a station.")


if __name__ == "__main__":
    asyncio.run(main())
