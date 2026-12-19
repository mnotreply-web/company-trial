# Vuln 1: Command Injection: `demo/app.py:13`

* Severity: High
* Category: `command_injection`
* Confidence: 9/10
* Description: The `/ping` route adds `request.args["host"]` straight onto `"ping -c1 "` and runs the result with `subprocess.run(..., shell=True)`. Nothing validates, quotes or allowlists the value, and the route has no authentication. Shell characters (`;`, `|`, `&&`, `$()`, backticks) are interpreted, and the command's stdout is sent back in the response.
* Exploit Scenario: An attacker requests `GET /ping?host=127.0.0.1;id` or `GET /ping?host=x$(cat%20/etc/passwd)`. This runs any command as the Flask process user and returns the output, which is full remote code execution. A reverse shell works the same way. Because the route is a GET, a malicious web page can also trigger it blindly through a victim's browser, for example `<img src="http://localhost:5000/ping?host=;...">`.
* Recommendation: Drop `shell=True` and pass an argument list: `subprocess.run(["ping", "-c1", "--", host], capture_output=True, text=True, timeout=5)`. Also check `host` first, either with `ipaddress.ip_address()` or a strict hostname regex, and reject any value starting with `-` so it can't be read as a ping option.

# Vuln 2: SQL Injection: `demo/app.py:9`

* Severity: High
* Category: `sql_injection`
* Confidence: 9/10
* Description: The `/user` route reads `name` from `request.args` (line 7) and inserts it into the SQL query with `%` string formatting: `"SELECT * FROM users WHERE name = '%s'" % name`. The route has no authentication, and `str(...fetchall())` returns the full result set in the response. The new code doesn't follow the rest of the repo, where queries go through parameterized SQLAlchemy.
* Exploit Scenario: `GET /user?name=' OR '1'='1` returns every row in `users`. A request like `GET /user?name=' UNION SELECT name,sql,... FROM sqlite_master--`, with the column count found by trial, dumps the schema and then any table in `app.db`. No authentication is needed.
* Recommendation: Use a parameterized query, `db.execute("SELECT * FROM users WHERE name = ?", (name,))`, or use the SQLAlchemy ORM the way the main app does.
