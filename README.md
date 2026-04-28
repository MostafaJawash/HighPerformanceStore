# HighPerformanceStore

A Django e-commerce backend built to demonstrate four advanced parallel-programming concepts: concurrency control, resource management, asynchronous messaging, and parallel batching.

## Architecture

```text
HighPerformanceStore/
|-- core/                  # Django settings, URLs, ASGI/WSGI, Celery app
|-- store/                 # Product/order domain, APIs, services, Celery tasks
|-- tests_performance/     # Benchmark scripts for the four university sessions
|-- manage.py
`-- requirements.txt
```

## Setup

```powershell
cd C:\Users\JUMBO_CO\Desktop\HighPerformanceStore
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py makemigrations store
python manage.py migrate
python manage.py seed_store --products 1000 --stock 100
python manage.py runserver
```

API examples:

```powershell
# Browse products
Invoke-RestMethod http://127.0.0.1:8000/api/products/

# Place a safe locked order
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/orders/place/ -ContentType 'application/json' -Body '{"customer_email":"a@b.com","product_id":1,"quantity":1,"safe":true,"async_email":false}'

# Trigger parallel batch price update
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/batch/price-update/ -ContentType 'application/json' -Body '{"percentage":"5.00","safe":true}'
```

## Session Mapping

| Session | Concept | Before | After | Key File |
|---|---|---|---|---|
| Session 1 | Concurrent Access and Data Integrity | `product.save()` after a plain read-modify-write | `transaction.atomic()` + `select_for_update()` pessimistic lock | `store/services.py` |
| Session 2 | Resource Management and Capacity Control | Start every CPU-heavy job directly/unbounded | Fixed-size `ThreadPoolExecutor` with N+1 worker style capacity | `store/services.py` |
| Session 3 | Messaging Queues and Async Processing | Simulated email blocks the request for 3 seconds | Celery enqueues the email through Redis and returns immediately | `store/tasks.py` |
| Session 4 | Divide and Conquer via Parallel Batching | Loop through products and call `.save()` one by one | Chunk IDs, process batches in parallel, write with `bulk_update()` | `store/services.py` |

## AOP Timing Decorator

`store/decorators.py` contains `@log_execution_time`, a Python decorator used as a lightweight Aspect-Oriented Programming technique. Timing/logging is kept separate from the business logic but can be applied to any service method.

## Performance Tests

Run these after installing dependencies and migrating the database.

```powershell
python tests_performance/test_race_condition.py
python tests_performance/test_resource_pool.py
python tests_performance/test_async_speed.py
python tests_performance/test_batch_efficiency.py
```

For the Celery benchmark, start Redis and a worker in separate terminals:

```powershell
redis-server
celery -A core worker -l info --pool=solo
```

Windows note: Celery's `--pool=solo` is the least surprising option for local demos.

## Before vs After Results Template

Actual numbers depend on your CPU, database, Redis availability, and product count. Fill this table from the benchmark output on your machine.

| Task | Before Result | After Result | Expected Improvement |
|---|---:|---:|---|
| Race condition | Lost updates, oversell, or inconsistent stock under real row-locking DBs | Correct stock and controlled failures | Data integrity |
| CPU resource burst | Many simultaneous worker threads and higher memory pressure | Bounded concurrent work | Server stability |
| Email response time | About 3 seconds | Milliseconds if Redis/Celery is running | Faster user response |
| Batch price update | Slow one-row `.save()` loop | Faster chunked `bulk_update()` | Less DB overhead |

## Important Database Note

SQLite is convenient for a classroom demo, but it serializes many writes and does not fully model row-level `SELECT FOR UPDATE` behavior. For the most convincing Session 1 demonstration, switch `DATABASES` to PostgreSQL or MySQL.

