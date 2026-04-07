# Hiusa — Face Attendance Monitoring System

Three services that work together:

| Service | Tech | Port |
|---|---|---|
| **Hiusa-Client** | React 19 + Vite | 5173 (dev) |
| **Hiusa-Backend** | Laravel 12 (PHP 8.2+) | 8000 |
| **python** | FastAPI + uvicorn | 8001 |

---

## Prerequisites

Install these before anything else.

| Tool | Minimum version | Download |
|---|---|---|
| **Node.js** | 18+ | https://nodejs.org |
| **PHP** | 8.2+ | https://windows.php.net/download (Windows) or system package manager |
| **Composer** | 2+ | https://getcomposer.org/download |
| **Python** | 3.10+ | https://www.python.org/downloads |
| **MySQL** | 8.0+ | https://dev.mysql.com/downloads/mysql |

---

## 1 — Database setup

Open MySQL and create the database:

```sql
CREATE DATABASE hiusa_backend CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

The Python service automatically adds the face-data columns to the `students` table on first run — no manual SQL needed for that.

---

## 2 — Backend (Laravel)

```bash
cd Hiusa-Backend

# Install PHP dependencies
composer install

# Copy environment file and open it
cp .env.example .env          # Windows: copy .env.example .env

# Generate app key
php artisan key:generate
```

Edit `.env` and set your database credentials:

```
DB_CONNECTION=mysql
DB_HOST=127.0.0.1
DB_PORT=3306
DB_DATABASE=hiusa_backend
DB_USERNAME=root
DB_PASSWORD=your_password_here
```

Then run migrations and start the server:

```bash
php artisan migrate
php artisan serve --port=8000
```

---

## 3 — Python face service

```bash
cd python

# Create and activate a virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Start the service
python main.py
```

The service starts on **http://127.0.0.1:8001**.

By default it connects to MySQL using the same `root` / no-password credentials.  
If your MySQL password is different, set these environment variables before running:

```bash
# Windows PowerShell
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "your_password_here"

# macOS / Linux
export MYSQL_USER=root
export MYSQL_PASSWORD=your_password_here
```

---

## 4 — Frontend (React)

```bash
cd Hiusa-Client

# Install Node dependencies
npm install

# Start the dev server
npm run dev
```

Open **http://localhost:5173** in your browser.

The Vite dev server proxies all `/api` requests to the Laravel backend at `http://127.0.0.1:8000` automatically — no extra configuration needed.

---

## Running everything together

Open **three separate terminals** and run one command in each:

```
Terminal 1 — Backend
  cd Hiusa-Backend && php artisan serve --port=8000

Terminal 2 — Python
  cd python && .venv\Scripts\activate && python main.py

Terminal 3 — Frontend
  cd Hiusa-Client && npm run dev
```

Then visit **http://localhost:5173**.

---

## How to use

1. **Add a student** — Fill in Student ID, Name, and Course in the "Add Student" form. This creates the record without any face data yet.
2. **Enroll a face** — Select the student from the dropdown, then click **Enroll Face**. Look directly at the camera for 12 seconds while it captures frames. The system builds a face profile from those frames.
3. **Take attendance** — Click **Check Attendance**. The camera scans for 3 seconds and runs a majority-vote match across all frames. A confirmation dialog appears showing the matched student's name and confidence score. Click **Yes, mark attendance** to log it, or **No, that's not me** to cancel.

---

## Troubleshooting

**"Python service is unreachable"**  
Make sure the Python service is running on port 8001 and your virtual environment is activated.

**"Enrollment failed / not enough frames"**  
Ensure there is good lighting and your face is clearly visible. The camera needs to detect a face in at least 5 frames out of the 12-second capture window.

**Laravel 500 errors**  
Run `php artisan migrate` again to make sure all tables exist, and check `Hiusa-Backend/storage/logs/laravel.log` for details.

**Camera not working**  
Make sure the browser has camera permission. In Chrome, click the camera icon in the address bar and allow access.
