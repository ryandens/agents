from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException

from auth import authenticated
from fitness import BodyWeight, Exercise, Mutation, Workout, WorkoutInput, summarize
from fitness_store import FitnessStore

router = APIRouter(prefix="/api/fitness", dependencies=[Depends(authenticated)])


def store():
    import main

    if main.pool is None:
        raise HTTPException(503, "Fitness storage is unavailable")
    return FitnessStore(main.pool)


Store = Annotated[FitnessStore, Depends(store)]


def write(user: dict, kind: str, payload: dict, action):
    from main import run_write

    return run_write(user, "fitness." + kind, payload, action)


@router.get("/body-weight", response_model=list[BodyWeight])
def body_weights(
    db: Store,
    user: Annotated[dict, Depends(authenticated)],
    owner: Annotated[str | None, Header(alias="X-Fitness-Owner")] = None,
):
    if owner is not None and owner != user["sub"]:
        raise HTTPException(
            403, "The signed-in account changed. Reload before continuing"
        )
    return db.body_weights(user["sub"])


@router.delete("/body-weight/{measurement_id}")
def delete_body_weight(
    measurement_id: UUID,
    db: Store,
    user: Annotated[dict, Depends(authenticated)],
    owner: Annotated[str | None, Header(alias="X-Fitness-Owner")] = None,
):
    if owner is not None and owner != user["sub"]:
        raise HTTPException(
            403, "The signed-in account changed. Reload before continuing"
        )
    return write(
        user,
        "delete_weight",
        {"id": str(measurement_id)},
        lambda: delete_weight(db, user["sub"], measurement_id),
    )


def delete_weight(db, actor, measurement_id):
    db.delete_body_weight(actor, measurement_id)
    return {"deleted": str(measurement_id)}


@router.get("/exercises", response_model=list[Exercise])
def exercises(db: Store):
    return db.exercises()


@router.post("/exercises", response_model=Exercise, status_code=201)
def add_exercise(
    data: Exercise, db: Store, user: Annotated[dict, Depends(authenticated)]
):
    return write(
        user,
        "exercise",
        data.model_dump(mode="json"),
        lambda: insert_exercise(db, data),
    )


def insert_exercise(db, data):
    if not db.add_exercise(data):
        raise HTTPException(409, "Exercise ID already exists")
    return data


@router.get("/workouts", response_model=list[Workout])
def workouts(db: Store):
    return db.list()


def validate_exercises(data, db):
    known = {e.id for e in db.exercises()}
    if any(e.exercise_id not in known for e in data.exercises):
        raise HTTPException(422, "Choose an existing exercise or create it first")


@router.post("/workouts", response_model=Workout, status_code=201)
def create(
    data: WorkoutInput, db: Store, user: Annotated[dict, Depends(authenticated)]
):
    return write(
        user, "create", data.model_dump(mode="json"), lambda: create_workout(db, data)
    )


def create_workout(db, data):
    validate_exercises(data, db)
    return db.save(data)


@router.put("/workouts/{workout_id}", response_model=Workout)
def update(
    workout_id: UUID,
    data: WorkoutInput,
    db: Store,
    user: Annotated[dict, Depends(authenticated)],
):
    return write(
        user,
        "update",
        {"id": str(workout_id), "data": data.model_dump(mode="json")},
        lambda: update_workout(db, workout_id, data),
    )


def update_workout(db, workout_id, data):
    validate_exercises(data, db)
    result = db.save(data, workout_id)
    if result is None:
        raise HTTPException(404, "Workout not found")
    return result


@router.delete("/workouts/{workout_id}", status_code=204)
def delete(workout_id: UUID, db: Store, user: Annotated[dict, Depends(authenticated)]):
    return write(
        user, "delete", {"id": str(workout_id)}, lambda: delete_workout(db, workout_id)
    )


def delete_workout(db, workout_id):
    if not db.delete(workout_id):
        raise HTTPException(404, "Workout not found")


@router.get("/summary")
def summary(db: Store):
    workouts = db.list()
    return {"workouts": len(workouts), "exercises": summarize(workouts, db.exercises())}


@router.post("/sync")
def sync(
    data: Mutation,
    db: Store,
    user: Annotated[dict, Depends(authenticated)],
    owner: Annotated[str, Header(alias="X-Fitness-Owner")],
):
    if owner != user["sub"]:
        raise HTTPException(
            403, "Sign in with the original account to sync these workouts"
        )
    return write(
        user,
        "sync",
        data.model_dump(mode="json"),
        lambda: sync_mutation(db, user["sub"], data),
    )


def sync_mutation(db, actor, data):
    db.sync(data, actor)
    return {"acknowledged": str(data.id)}


def dispatch_fitness_operation(kind, payload, actor, db):
    match kind:
        case "fitness.delete_weight":
            return 200, delete_weight(db, actor, UUID(payload["id"]))
        case "fitness.exercise":
            return 201, insert_exercise(db, Exercise.model_validate(payload))
        case "fitness.create":
            return 201, create_workout(db, WorkoutInput.model_validate(payload))
        case "fitness.update":
            return 200, update_workout(
                db, UUID(payload["id"]), WorkoutInput.model_validate(payload["data"])
            )
        case "fitness.delete":
            return 204, delete_workout(db, UUID(payload["id"]))
        case "fitness.sync":
            return 200, sync_mutation(db, actor, Mutation.model_validate(payload))
        case _:
            raise HTTPException(422, "Unknown queued write")
