# Rollback

## How deployment works

On every push to `main`, after lint and tests pass, the pipeline deploys the full stack
(app, database, RabbitMQ) on the team laptop with `docker compose up -d --build`
and then checks `http://localhost:8000/health`.

## Automatic rollback

Before each deployment, the pipeline tags the running image as `paylink-app:previous`.
If the health check fails (30 attempts, 2 seconds apart), the pipeline runs:

    docker tag paylink-app:previous paylink-app:latest
    docker compose up -d --no-build

This restarts the last working version.

## Manual rollback

Run the same two commands on the deployment laptop, then check
`http://localhost:8000/health`.

To return to an older version of the code:

    git checkout <older-commit>
    docker compose up -d --build

## Limits

- The first deployment has no previous image, so there is nothing to roll back to.
- Database data is kept in the `pgdata` volume and is not changed by a rollback.
