# SQL Application

A Windows desktop app for viewing, adding, editing and deleting rows in a MySQL or MariaDB
database. It reads the database's structure and builds its tables and forms from that, so it
works with any schema.

## Start

You need [Python 3.10 or newer](https://www.python.org/downloads/) and a reachable MySQL or
MariaDB server.

Double-click **`run.bat`**. The first run downloads the libraries it needs.

Then enter your connection details. For a server on the same PC that is usually host
`127.0.0.1` and port `3306`. If you tick "Remember password", the password is kept in Windows
Credential Manager.

The database user needs `SELECT`, `INSERT`, `UPDATE` and `DELETE` on the database.

To get a single `.exe` that runs without Python, run `build_exe.bat` after `run.bat`.

On Linux or macOS: `pip install -r requirements.txt`, then `python -m sqlapp`.

### Try it with sample data

```
mysql -u root -p < sample/demo.sql
```

This creates a database called `sqlapp_demo`. Run it from Command Prompt; PowerShell doesn't
support `<`.

## Use

| To | Do this |
|---|---|
| Read | Choose a table. Click a header to sort, or use the filter bar. |
| Create | **Add row**, or Ctrl+N |
| Update | Double-click a row, or select it and press Enter |
| Delete | Select one or more rows and press **Delete** |
| Refresh | F5 |

In forms, **NULL** stores no value, which is different from empty text. **Automatic** lets the
database fill the column in.

## Limits

- Tables with no primary key, and no unique key that excludes NULL, can be viewed and added to
  but not edited, because a single row can't be identified safely. Views are read-only.
- BLOB and geometry columns show only their size and can't be edited.
- The app changes rows, not table structure.
- If someone else changes a value while you're editing it, your save is refused rather than
  overwriting theirs.

## Development

```
pip install -r requirements-dev.txt
pytest
```

Tests that need a server are skipped unless `SQLAPP_TEST_HOST` is set (also `_PORT`, `_USER`,
`_PASSWORD`). Use a throwaway server: the tests create and drop their own databases.
`sqlapp/db.py` holds all the SQL and doesn't depend on Qt.
