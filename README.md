# HighPerformanceStore

A Django e-commerce backend built to demonstrate high-performance distributed-systems concepts: concurrency control, resource management, asynchronous messaging, parallel batching, distributed caching, optimistic locking, ACID checkout, AOP monitoring, and stress benchmarking.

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

# Trigger parallel daily sales audit
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/batch/daily-sales-audit/ -ContentType 'application/json' -Body '{"batch_size":1000}'
```

## Session Mapping

| Session | Concept | Before | After | Key File |
|---|---|---|---|---|
| Session 1 | Concurrent Access and Data Integrity | `product.save()` after a plain read-modify-write | `transaction.atomic()` + `select_for_update()` pessimistic lock | `store/services.py` |
| Session 2 | Resource Management and Capacity Control | Start every CPU-heavy job directly/unbounded | Fixed-size `ThreadPoolExecutor` with N+1 worker style capacity | `store/services.py` |
| Session 3 | Messaging Queues and Async Processing | Simulated email blocks the request for 3 seconds | Celery enqueues the email through Redis and returns immediately | `store/tasks.py` |
| Session 4 | Background Batch Processing via Daily Sales Inventory Audit | Loop through `OrderItem` sales records sequentially and aggregate totals one by one | Chunk sales records, process chunks in parallel, and upsert `DailyReport` summaries | `store/services.py` |
| Requirement 5/6 | Redis Cache-Aside Catalog | Repeated hot reads query PostgreSQL | Product and top-selling reads use Redis TTL cache with service-level invalidation | `store/services.py` |
| Requirement 7 | Optimistic Concurrency Control | Only pessimistic locking is available | `Product.version` compare-and-swap update with bounded retries | `store/models.py`, `store/services.py` |
| Requirement 8 | ACID Checkout | Multi-step checkout can leak side effects if not bounded | Payment mock, stock decrement, order creation, cart cleanup, and email dispatch are wrapped with `transaction.atomic()`/`on_commit()` | `store/services.py` |
| Requirement 9/10 | AOP Metrics and 100-User Stress | Timing mixed into business logic or absent | Decorator records timing, thread IDs, errors; stress script compares naive/pessimistic/optimistic flows | `store/decorators.py`, `tests_performance/test_system_stress.py` |

Requirement 4 demonstrates Background Batch Processing via a Daily Sales Inventory Audit, using Divide & Conquer (Chunking) to process massive datasets without blocking the database. It replaces naive sequential processing with a parallelized analytics pipeline.

## AOP Timing Decorator

`store/decorators.py` contains `@log_execution_time`, a Python decorator used as a lightweight Aspect-Oriented Programming technique. Timing/logging is kept separate from the business logic but can be applied to any service method.

## Performance Tests

Run these after installing dependencies and migrating the database.

```powershell
python tests_performance/test_race_condition.py
python tests_performance/test_resource_pool.py
python tests_performance/test_async_speed.py
python tests_performance/test_batch_efficiency.py
python tests_performance/test_req5_load_distribution.py
python tests_performance/test_req6_distributed_caching.py
python tests_performance/test_req7_concurrency_control.py
python tests_performance/test_req8_transaction_integrity.py
python tests_performance/test_req9_stress_testing.py
python tests_performance/test_req10_benchmarking_bottleneck.py
```

For the Celery benchmark, start Redis and a worker in separate terminals:

```powershell
redis-server
celery -A core worker -l info --pool=solo
```

Windows note: Celery's `--pool=solo` is the least surprising option for local demos.

Redis is also used for product catalog cache-aside reads. By default the cache uses `redis://localhost:6379/2`; override it with `PRODUCT_CACHE_REDIS_URL` and tune TTL with `PRODUCT_CACHE_TTL_SECONDS`.

## Before vs After Results Template

Actual numbers depend on your CPU, database, Redis availability, and product count. Fill this table from the benchmark output on your machine.

| Task | Before Result | After Result | Expected Improvement |
|---|---:|---:|---|
| Race condition | Lost updates, oversell, or inconsistent stock under real row-locking DBs | Correct stock and controlled failures | Data integrity |
| CPU resource burst | Many simultaneous worker threads and higher memory pressure | Bounded concurrent work | Server stability |
| Email response time | About 3 seconds | Milliseconds if Redis/Celery is running | Faster user response |
| Daily sales audit | Slow single-thread scan over sales records | Faster chunked parallel aggregation into `DailyReport` rows | Scalable reporting pipeline |

## Important Database Note

SQLite is convenient for a classroom demo, but it serializes many writes and does not fully model row-level `SELECT FOR UPDATE` behavior. For the most convincing Session 1 demonstration, switch `DATABASES` to PostgreSQL or MySQL.

