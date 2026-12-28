"""Proxima — Repository Intelligence.
Extracts code structure, dependencies, and imports from python and JS codebases.
"""

import os
import ast
import re
import json
import time
import uuid
import sqlite3
import hashlib
import logging
import atexit
import threading
import traceback
import subprocess
from pathlib import Path

# Schema Version for DB migrations
SCHEMA_VERSION = 2

INDEX_SKIP_DIRS = {
    "node_modules", "__pycache__", "venv", "dist", "build", "out", "target", "vendor", "coverage",
    "bower_components", "site-packages", "jspm_packages", "Pods", "DerivedData",
}
MAX_INDEX_FILES = 20000
MAX_SCANNED_FILES = 300000
INDEX_REFRESH_S = 10.0
INDEX_WAIT_S = 20.0
SUMMARY_SCHEMA_VERSION = 1
COMPRESSION_VERSION = "v1"

def _detect_line_ending(raw: str) -> str:
    """Returns the file's dominant line ending ("\r\n" or "\n") to prevent CRLF changes on Windows."""
    crlf = raw.count("\r\n")
    lf = raw.count("\n") - crlf
    return "\r\n" if crlf > lf else "\n"

def invalidate_parent_summaries(conn, file_path: str):
    parts = file_path.replace("\\", "/").split('/')
    cur = conn.cursor()
    try:
        cur.execute("UPDATE modules SET dirty = 1 WHERE path = '.';")
        for i in range(1, len(parts)):
            dir_path = "/".join(parts[:i])
            cur.execute("UPDATE modules SET dirty = 1 WHERE path = ?;", (dir_path,))
    except Exception:
        pass

def ensure_modules_exist(conn, workspace_path: str):
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT path FROM files;")
    paths = [row[0] for row in cur.fetchall()]
    
    directories = {'.'}
    for p in paths:
        parts = p.split('/')
        for i in range(1, len(parts)):
            directories.add("/".join(parts[:i]))

    # Preload modules once (path -> id) parent-first to prevent N+1 queries on deep directory trees.
    cur.execute("SELECT path, id FROM modules;")
    path_to_id = {row[0]: row[1] for row in cur.fetchall()}

    sorted_dirs = sorted(list(directories), key=lambda x: (x.count('/'), len(x)))
    for d in sorted_dirs:
        if d in path_to_id:
            continue
        if d == '.':
            parent_id = None
        else:
            parts = d.split('/')
            parent_path = '/'.join(parts[:-1]) if len(parts) > 1 else '.'
            parent_id = path_to_id.get(parent_path)

        cur.execute(
            "INSERT INTO modules (path, parent_id, dirty, schema_version) VALUES (?, ?, ?, ?);",
            (d, parent_id, 1, SCHEMA_VERSION)
        )
        path_to_id[d] = cur.lastrowid
    conn.commit()

# Global Repository Registry
_REPO_INDEXES = {}
_REPO_LOCK = threading.Lock()

@atexit.register
def close_all_active_connections():
    with _REPO_LOCK:
        for repo in list(_REPO_INDEXES.values()):
            try:
                repo.close_all_connections()
            except Exception:
                pass


class PyVisitor(ast.NodeVisitor):
    def __init__(self):
        self.symbols = []
        self.imports = []
        self.references = []
        self.relations = []
        self.scope_stack = []

    def current_scope(self):
        return ".".join(self.scope_stack)

    def visit_ClassDef(self, node):
        name = node.name
        parent = self.current_scope()
        fqn = f"{parent}.{name}" if parent else name
        
        self.symbols.append({
            "name": name,
            "fully_qualified_name": fqn,
            "type": "class",
            "start_line": node.lineno,
            "end_line": node.end_lineno if hasattr(node, "end_lineno") else node.lineno,
            "signature": f"class {name}"
        })
        
        for base in node.bases:
            target_name = None
            if isinstance(base, ast.Name):
                target_name = base.id
            elif isinstance(base, ast.Attribute):
                target_name = base.attr
                
            if target_name:
                self.relations.append({
                    "source_fqn": fqn,
                    "target_fqn": target_name,
                    "relation_type": "inherits"
                })

        if parent:
            self.relations.append({
                "source_fqn": parent,
                "target_fqn": fqn,
                "relation_type": "contains"
            })

        self.scope_stack.append(name)
        self.generic_visit(node)
        self.scope_stack.pop()

    def visit_FunctionDef(self, node):
        self.visit_any_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node):
        self.visit_any_function(node, is_async=True)

    def visit_any_function(self, node, is_async=False):
        name = node.name
        parent = self.current_scope()
        fqn = f"{parent}.{name}" if parent else name
        
        prefix = "async " if is_async else ""
        self.symbols.append({
            "name": name,
            "fully_qualified_name": fqn,
            "type": "function",
            "start_line": node.lineno,
            "end_line": node.end_lineno if hasattr(node, "end_lineno") else node.lineno,
            "signature": f"{prefix}def {name}"
        })

        if parent:
            self.relations.append({
                "source_fqn": parent,
                "target_fqn": fqn,
                "relation_type": "contains"
            })

        self.scope_stack.append(name)
        self.generic_visit(node)
        self.scope_stack.pop()

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.append({
                "module_path": alias.name,
                "symbol_name": alias.asname or alias.name.split('.')[-1],
                "line_number": node.lineno,
                "is_local": False
            })

    def visit_ImportFrom(self, node):
        module_path = node.module or ""
        is_local = (node.level or 0) > 0 or module_path.startswith(".")
        for alias in node.names:
            self.imports.append({
                "module_path": module_path,
                "symbol_name": alias.asname or alias.name,
                "line_number": node.lineno,
                "is_local": is_local
            })

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.references.append({
                "symbol_name": node.id,
                "line": node.lineno,
                "column": node.col_offset,
                "kind": "name"
            })
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if isinstance(node.ctx, ast.Load):
            # col_offset points at expression start, so we calculate the exact attribute name
            # start using end_col_offset to ensure line/column self-consistency for rename_symbol.
            line = node.lineno
            column = node.col_offset
            end_col = getattr(node, "end_col_offset", None)
            end_line = getattr(node, "end_lineno", None)
            if end_col is not None and end_line is not None:
                line = end_line
                column = end_col - len(node.attr)
            self.references.append({
                "symbol_name": node.attr,
                "line": line,
                "column": column,
                "kind": "attribute"
            })
        self.generic_visit(node)


class RepositoryIndex:
    def __init__(self, db_path: str, workspace_path: str):
        self.db_path = os.path.abspath(db_path)
        self.workspace_path = os.path.abspath(workspace_path)
        self.active_session_id = None
        self.cancel_event = threading.Event()
        self.current_generation = 0
        self._is_indexing_active = False
        self._lock = threading.Lock()
        
        # Diagnostics metrics
        self.last_index_duration_ms = 0.0
        self.last_successful_index = "Never"
        self.last_error_count = 0
        self.last_indexed_files = 0
        self.last_rebuild_at = "Never"
        
        # Scoped connection states (prevents different repo instances sharing caches)
        self._thread_local = threading.local()
        self._connections = set()
        self._connections_lock = threading.Lock()
        self._db_write_lock = threading.Lock()  # Serializes transactions

        # Ensure directories and SQLite structure exists
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.init_db()

    def get_db_connection(self):
        if not hasattr(self._thread_local, "conn"):
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            self._thread_local.conn = conn
            with self._connections_lock:
                self._connections.add(conn)
        return self._thread_local.conn

    def close_thread_connection(self):
        conn = getattr(self._thread_local, "conn", None)
        if conn:
            try:
                conn.close()
            except Exception:
                pass
            with self._connections_lock:
                self._connections.discard(conn)
            delattr(self._thread_local, "conn")

    def close_all_connections(self):
        with self._connections_lock:
            for conn in self._connections:
                try:
                    conn.close()
                except Exception:
                    pass
            self._connections.clear()

    def init_db(self):
        conn = self.get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT schema_version FROM metadata LIMIT 1;")
            row = cur.fetchone()
            if not row or row[0] != SCHEMA_VERSION:
                reason = f"Schema mismatch (expected {SCHEMA_VERSION}, got {row[0] if row else 'None'})"
                logging.warning(f"Index DB migration triggered: {reason}. Rebuilding database...")
                self.recreate_tables(conn)
        except sqlite3.OperationalError as e:
            logging.warning(f"Index DB initialization triggered (reason: {e}). Rebuilding database...")
            self.recreate_tables(conn)

    def recreate_tables(self, conn):
        with self._db_write_lock:
            cur = conn.cursor()
            cur.execute("DROP TABLE IF EXISTS tests;")
            cur.execute("DROP TABLE IF EXISTS modules;")
            cur.execute("DROP TABLE IF EXISTS dependency_pack_cache;")
            cur.execute("DROP TABLE IF EXISTS index_stats;")
            cur.execute("DROP TABLE IF EXISTS parse_errors;")
            cur.execute("DROP TABLE IF EXISTS dependencies;")
            cur.execute("DROP TABLE IF EXISTS imports;")
            cur.execute('DROP TABLE IF EXISTS "references";')
            cur.execute("DROP TABLE IF EXISTS relations;")
            cur.execute("DROP TABLE IF EXISTS symbols;")
            cur.execute("DROP TABLE IF EXISTS files;")
            cur.execute("DROP TABLE IF EXISTS metadata;")
            
            cur.execute("""
                CREATE TABLE metadata (
                    schema_version INTEGER,
                    index_version TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("INSERT INTO metadata (schema_version) VALUES (?);", (SCHEMA_VERSION,))

            cur.execute("""
                CREATE TABLE files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE,
                    mtime REAL,
                    hash TEXT,
                    generation INTEGER,
                    indexed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            cur.execute("""
                CREATE TABLE symbols (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id INTEGER,
                    name TEXT,
                    fully_qualified_name TEXT,
                    type TEXT,
                    start_line INTEGER,
                    end_line INTEGER,
                    signature TEXT,
                    FOREIGN KEY (file_id) REFERENCES files (id) ON DELETE CASCADE,
                    UNIQUE(fully_qualified_name, file_id)
                );
            """)

            cur.execute("""
                CREATE TABLE relations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_symbol_id INTEGER,
                    target_symbol_id INTEGER,
                    relation_type TEXT,
                    FOREIGN KEY (source_symbol_id) REFERENCES symbols (id) ON DELETE CASCADE,
                    FOREIGN KEY (target_symbol_id) REFERENCES symbols (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE "references" (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol_name TEXT,
                    fully_qualified_name TEXT,
                    file_id INTEGER,
                    line INTEGER,
                    column INTEGER,
                    kind TEXT,
                    FOREIGN KEY (file_id) REFERENCES files (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE imports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id INTEGER,
                    module_path TEXT,
                    symbol_name TEXT,
                    line_number INTEGER,
                    is_local INTEGER,
                    FOREIGN KEY (file_id) REFERENCES files (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE dependencies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    caller_file_id INTEGER,
                    callee_file_id INTEGER,
                    dependency_type TEXT,
                    line_number INTEGER,
                    resolution_confidence REAL,
                    FOREIGN KEY (caller_file_id) REFERENCES files (id) ON DELETE CASCADE,
                    FOREIGN KEY (callee_file_id) REFERENCES files (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE parse_errors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id INTEGER,
                    parser TEXT,
                    severity TEXT,
                    error_hash TEXT,
                    error TEXT,
                    traceback TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (file_id) REFERENCES files (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE index_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    generation INTEGER,
                    files_indexed INTEGER,
                    symbols_indexed INTEGER,
                    references_indexed INTEGER,
                    duration_ms REAL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            cur.execute("""
                CREATE TABLE modules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE,
                    summary TEXT,
                    parent_id INTEGER,
                    dirty INTEGER DEFAULT 0,
                    schema_version INTEGER DEFAULT 2,
                    FOREIGN KEY (parent_id) REFERENCES modules (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE dependency_pack_cache (
                    file_id INTEGER PRIMARY KEY,
                    file_hash TEXT,
                    summary_schema_version INTEGER,
                    compression_version TEXT,
                    compressed_payload TEXT,
                    FOREIGN KEY (file_id) REFERENCES files (id) ON DELETE CASCADE
                );
            """)

            cur.execute("""
                CREATE TABLE tests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    test_file_id INTEGER,
                    target_file_id INTEGER,
                    framework TEXT,
                    FOREIGN KEY (test_file_id) REFERENCES files (id) ON DELETE CASCADE,
                    FOREIGN KEY (target_file_id) REFERENCES files (id) ON DELETE CASCADE
                );
            """)

            # Indexes for O(log n) lookups
            cur.execute("CREATE INDEX idx_symbols_fqn ON symbols(fully_qualified_name);")
            cur.execute("CREATE INDEX idx_symbols_file_id ON symbols(file_id);")
            cur.execute("CREATE INDEX idx_symbols_name ON symbols(name);")
            cur.execute('CREATE INDEX idx_references_fqn ON "references"(fully_qualified_name);')
            cur.execute('CREATE INDEX idx_references_file_id ON "references"(file_id);')
            cur.execute('CREATE INDEX idx_references_sym_name ON "references"(symbol_name);')
            cur.execute('CREATE INDEX idx_references_fqn_file ON "references"(fully_qualified_name, file_id);')
            cur.execute("CREATE INDEX idx_dependencies_caller ON dependencies(caller_file_id);")
            cur.execute("CREATE INDEX idx_dependencies_callee ON dependencies(callee_file_id);")
            cur.execute("CREATE INDEX idx_imports_file_id ON imports(file_id);")
            cur.execute("CREATE INDEX idx_imports_fid_name ON imports(file_id, symbol_name);")
            cur.execute("CREATE INDEX idx_parse_errors_file_id ON parse_errors(file_id);")
            conn.commit()
            self.last_rebuild_at = time.strftime("%Y-%m-%d %H:%M:%S")

    def start_session(self) -> str:
        with self._lock:
            self.cancel_event.clear()
            self.active_session_id = str(uuid.uuid4())
            self.current_generation = max(self.current_generation + 1, time.time_ns())
            self._is_indexing_active = True
            return self.active_session_id

    def cancel_session(self):
        with self._lock:
            self.cancel_event.set()
            self.active_session_id = None
            self._is_indexing_active = False
            logging.info("Indexing session cancelled cooperatively.")

    def is_session_active(self, session_id) -> bool:
        return self.active_session_id == session_id and not self.cancel_event.is_set()

    def index_workspace(self):
        session_id = self.start_session()
        start_time = time.time()
        conn = self.get_db_connection()
        
        # Ensure WAL mode configuration
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        
        existing_db_files = {}
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, path, mtime, hash FROM files;")
            for fid, fpath, fmtime, fhash in cur.fetchall():
                existing_db_files[fpath] = (fid, fmtime, fhash)
        except Exception as e:
            logging.warning(f"Error fetching cached files: {e}")
            self.close_thread_connection()
            return
            
        include_extensions = {".py", ".js", ".ts", ".jsx", ".tsx"}
        
        files_on_disk = set()
        dirty_files = []
        partial = False
        scanned = 0
        
        # 1. Walk directory tree
        for root, dirs, filenames in os.walk(self.workspace_path):
            if not self.is_session_active(session_id):
                self.close_thread_connection()
                return
                
            dirs[:] = [d for d in dirs if d not in INDEX_SKIP_DIRS and not d.startswith(".")]
            scanned += len(filenames)
            if partial or scanned > MAX_SCANNED_FILES:
                partial = True
                break
            
            for fname in filenames:
                ext = os.path.splitext(fname)[1].lower()
                if ext not in include_extensions:
                    continue
                if len(files_on_disk) >= MAX_INDEX_FILES:
                    partial = True
                    break
                    
                full_path = os.path.abspath(os.path.join(root, fname))
                rel_path = os.path.relpath(full_path, os.path.abspath(self.workspace_path)).replace("\\", "/")
                files_on_disk.add(rel_path)
                
                try:
                    mtime = os.path.getmtime(full_path)
                except OSError:
                    continue
                    
                if rel_path in existing_db_files:
                    fid, db_mtime, db_hash = existing_db_files[rel_path]
                    if abs(mtime - db_mtime) < 1e-4:
                        continue
                        
                dirty_files.append((rel_path, full_path, mtime))

        self.last_partial = partial
        # 2. Handle deleted files (full walks only; a capped walk misses files)
        deleted_files = set() if partial else set(existing_db_files.keys()) - files_on_disk
        if deleted_files:
            with self._db_write_lock:
                with conn:
                    for del_file in deleted_files:
                        try:
                            conn.execute("DELETE FROM files WHERE path = ?;", (del_file,))
                            invalidate_parent_summaries(conn, del_file)
                        except Exception as e:
                            logging.warning(f"Failed to delete records for file {del_file}: {e}")

        # 3. First pass: Pre-register/Update files in SQLite and read contents
        dirty_files_to_parse = []
        error_count = 0
        
        for rel_path, full_path, mtime in dirty_files:
            if not self.is_session_active(session_id):
                self.close_thread_connection()
                return
                
            try:
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                fhash = hashlib.md5(content.encode("utf-8")).hexdigest()
            except Exception as e:
                logging.warning(f"Failed to read file {rel_path}: {e}")
                continue
                
            with self._db_write_lock:
                with conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT id FROM files WHERE path = ?;", (rel_path,))
                        row = cur.fetchone()
                        if row:
                            file_id = row[0]
                            cur.execute(
                                "UPDATE files SET mtime = ?, hash = ?, generation = ?, indexed_at = CURRENT_TIMESTAMP WHERE id = ?;",
                                (mtime, fhash, self.current_generation, file_id)
                            )
                            # Manually clean up old child rows for this updated file to preserve dependencies pointing to it
                            cur.execute("DELETE FROM symbols WHERE file_id = ?;", (file_id,))
                            cur.execute('DELETE FROM "references" WHERE file_id = ?;', (file_id,))
                            cur.execute("DELETE FROM imports WHERE file_id = ?;", (file_id,))
                            cur.execute("DELETE FROM dependencies WHERE caller_file_id = ?;", (file_id,))
                            cur.execute("DELETE FROM parse_errors WHERE file_id = ?;", (file_id,))
                            cur.execute("DELETE FROM dependency_pack_cache WHERE file_id = ?;", (file_id,))
                            invalidate_parent_summaries(conn, rel_path)
                        else:
                            cur.execute(
                                "INSERT INTO files (path, mtime, hash, generation) VALUES (?, ?, ?, ?);",
                                (rel_path, mtime, fhash, self.current_generation)
                            )
                            file_id = cur.lastrowid
                            invalidate_parent_summaries(conn, rel_path)
                        dirty_files_to_parse.append((rel_path, full_path, file_id, content))
                    except Exception as e:
                        logging.warning(f"Error preparing database entry for {rel_path}: {e}")
                        continue

        # 4. Second pass: Parse files and insert code intelligence relationships
        files_indexed = 0
        symbols_indexed = 0
        references_indexed = 0
        
        for rel_path, full_path, file_id, content in dirty_files_to_parse:
            if not self.is_session_active(session_id):
                self.close_thread_connection()
                return
                
            parsed_data = None
            parser_name = "python" if rel_path.endswith(".py") else "acorn"
            
            try:
                if rel_path.endswith(".py"):
                    parsed_data = parse_python_file(content)
                else:
                    parsed_data = parse_js_file_with_node(full_path)
            except Exception as e:
                error_count += 1
                err_msg = str(e)
                err_hash = hashlib.md5(err_msg.encode("utf-8")).hexdigest()
                tb = traceback.format_exc()
                with self._db_write_lock:
                    with conn:
                        try:
                            conn.execute(
                                """INSERT INTO parse_errors 
                                (file_id, parser, severity, error_hash, error, traceback)
                                VALUES (?, ?, ?, ?, ?, ?);""",
                                (file_id, parser_name, "error", err_hash, err_msg, tb)
                            )
                        except Exception:
                            pass
                continue

            if parsed_data:
                with self._db_write_lock:
                    with conn:
                        try:
                            cur = conn.cursor()
                            fqn_to_id = {}
                            
                            for sym in parsed_data.get("symbols", []):
                                cur.execute(
                                    """INSERT OR REPLACE INTO symbols 
                                    (file_id, name, fully_qualified_name, type, start_line, end_line, signature)
                                    VALUES (?, ?, ?, ?, ?, ?, ?);""",
                                    (file_id, sym["name"], sym["fully_qualified_name"], sym["type"],
                                     sym["start_line"], sym["end_line"], sym["signature"])
                                )
                                sym_id = cur.lastrowid
                                fqn_to_id[sym["fully_qualified_name"]] = sym_id
                                symbols_indexed += 1
                                
                            for rel in parsed_data.get("relations", []):
                                sid = fqn_to_id.get(rel["source_fqn"])
                                tid = fqn_to_id.get(rel["target_fqn"])
                                # Fallback search symbols by name if not FQN matches
                                if not tid:
                                    cur.execute("SELECT id FROM symbols WHERE name = ? LIMIT 1;", (rel["target_fqn"],))
                                    row = cur.fetchone()
                                    if row:
                                        tid = row[0]
                                if sid and tid:
                                    cur.execute(
                                        "INSERT INTO relations (source_symbol_id, target_symbol_id, relation_type) VALUES (?, ?, ?);",
                                        (sid, tid, rel["relation_type"])
                                    )
                                    
                            for imp in parsed_data.get("imports", []):
                                cur.execute(
                                    """INSERT INTO imports 
                                    (file_id, module_path, symbol_name, line_number, is_local)
                                    VALUES (?, ?, ?, ?, ?);""",
                                    (file_id, imp["module_path"], imp["symbol_name"], imp["line_number"], 1 if imp["is_local"] else 0)
                                )
                                
                            for ref in parsed_data.get("references", []):
                                cur.execute(
                                    """INSERT INTO "references" 
                                    (symbol_name, fully_qualified_name, file_id, line, column, kind)
                                    VALUES (?, ?, ?, ?, ?, ?);""",
                                    (ref["symbol_name"], ref.get("fully_qualified_name", ""), file_id, ref["line"], ref["column"], ref["kind"])
                                )
                                references_indexed += 1
                                
                            # Mapping dependencies (forward graph)
                            for imp in parsed_data.get("imports", []):
                                module_path = imp["module_path"]
                                clean_module = module_path.replace(".", "/")
                                potential_paths = [
                                    clean_module + ".py",
                                    clean_module + "/__init__.py",
                                    clean_module + ".js",
                                    clean_module + ".ts",
                                    clean_module + ".tsx",
                                    clean_module + "/index.js",
                                    clean_module + "/index.ts"
                                ]
                                if module_path != clean_module:
                                    potential_paths.extend([
                                        module_path + ".py",
                                        module_path + ".js",
                                        module_path + ".ts",
                                        module_path + ".tsx"
                                    ])
                                    
                                for p in potential_paths:
                                    p_clean = p.lstrip("./").lstrip("../")
                                    if not p_clean:
                                        continue
                                    # Match path-component boundary to prevent incorrect suffix matches like myutils.py.
                                    cur.execute("SELECT id, path FROM files WHERE path LIKE ? LIMIT 10;", (f"%{p_clean}",))
                                    _target = p_clean.replace("\\", "/")
                                    matched_id = None
                                    for cand_id, cand_path in cur.fetchall():
                                        _norm = (cand_path or "").replace("\\", "/")
                                        if _norm == _target or _norm.endswith("/" + _target):
                                            matched_id = cand_id
                                            break
                                    if matched_id is not None:
                                        confidence = 1.0 if imp["is_local"] else 0.8
                                        cur.execute(
                                            """INSERT INTO dependencies 
                                            (caller_file_id, callee_file_id, dependency_type, line_number, resolution_confidence)
                                            VALUES (?, ?, ?, ?, ?);""",
                                            (file_id, matched_id, "import", imp["line_number"], confidence)
                                        )
                                        break
                                            
                            files_indexed += 1
                        except Exception as e:
                            logging.warning(f"Error saving database records for {rel_path}: {e}")

        # 4. Save Stats
        duration_ms = (time.time() - start_time) * 1000.0
        with self._db_write_lock:
            with conn:
                try:
                    conn.execute(
                        """INSERT INTO index_stats 
                        (generation, files_indexed, symbols_indexed, references_indexed, duration_ms)
                        VALUES (?, ?, ?, ?, ?);""",
                        (self.current_generation, files_indexed, symbols_indexed, references_indexed, duration_ms)
                    )
                except Exception:
                    pass

        # Update diagnostics variables
        self.last_index_duration_ms = duration_ms
        self.last_error_count = error_count
        self.last_indexed_files = files_indexed
        self.last_successful_index = time.strftime("%Y-%m-%d %H:%M:%S")
        self._is_indexing_active = False
        
        # Ensure directory modules exist hierarchically
        try:
            ensure_modules_exist(conn, self.workspace_path)
        except Exception as e:
            logging.warning(f"Error ensuring modules exist: {e}")
            
        self.close_thread_connection()


# Global Repository Registry is defined at the top of the file

def get_repo_index(path: str = ".") -> RepositoryIndex:
    root_path = os.path.abspath(path)
    project_root = root_path
    current = root_path
    
    while True:
        if (os.path.exists(os.path.join(current, "package.json")) or
            os.path.exists(os.path.join(current, "pyproject.toml")) or
            os.path.exists(os.path.join(current, "Cargo.toml")) or
            os.path.exists(os.path.join(current, ".git")) or
            os.path.exists(os.path.join(current, "requirements.txt"))):
            project_root = current
            break
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent

    with _REPO_LOCK:
        if project_root not in _REPO_INDEXES:
            _REPO_INDEXES[project_root] = RepositoryIndex(_index_db_path(project_root), project_root)
        return _REPO_INDEXES[project_root]


def _index_db_path(project_root: str) -> str:
    """Index location, kept outside the project folder."""
    base = os.environ.get("PROXIMA_AGENT_INDEX_DIR") or os.path.join(
        os.path.expanduser("~"), ".proxima-agent", "code-index")
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.basename(project_root.rstrip("\\/")) or "root")[:40]
    digest = hashlib.sha1(os.path.normcase(os.path.abspath(project_root)).encode("utf-8")).hexdigest()[:12]
    return os.path.join(base, f"{name}-{digest}", "index.db")


def _too_broad(root: str) -> bool:
    r = os.path.normcase(os.path.abspath(root))
    home = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    drive_root = os.path.normcase(os.path.splitdrive(os.path.abspath(root))[0] + os.sep)
    return r in (home, drive_root, os.path.normcase(os.path.abspath(os.sep)))


def _refresh(repo: "RepositoryIndex") -> None:
    try:
        repo.index_workspace()
    except Exception as e:
        logging.warning(f"Code index refresh failed for {repo.workspace_path}: {e}")
    finally:
        repo._refreshed_at = time.time()
        if getattr(repo, "_refresh_thread", None) is threading.current_thread():
            repo._is_indexing_active = False


def ensure_index(path: str = ".", wait: float = INDEX_WAIT_S) -> "RepositoryIndex":
    """Incrementally updated index; a first build longer than `wait` s continues in the background."""
    repo = get_repo_index(path)
    if _too_broad(repo.workspace_path):
        raise ValueError(
            f"'{repo.workspace_path}' is a whole drive or home folder, not a project. "
            "Give the project folder in 'path' (or call set_working_folder first).")
    with _REPO_LOCK:
        thread = getattr(repo, "_refresh_thread", None)
        stale = time.time() - getattr(repo, "_refreshed_at", 0.0) > INDEX_REFRESH_S
        if (thread is None or not thread.is_alive()) and stale:
            thread = threading.Thread(target=_refresh, args=(repo,), daemon=True, name="proxima-code-index")
            repo._refresh_thread = thread
            thread.start()
    if thread is not None and thread.is_alive() and wait > 0:
        thread.join(wait)
    return repo


def index_note(path: str = ".") -> str:
    """A short warning when answers may be incomplete, else an empty string."""
    try:
        repo = get_repo_index(path)
    except Exception:
        return ""
    thread = getattr(repo, "_refresh_thread", None)
    if thread is not None and thread.is_alive():
        return ("Note: the code index is still being built, so this answer may be incomplete. "
                "Ask again in a minute.")
    if getattr(repo, "last_partial", False):
        return (f"Note: only the first {MAX_INDEX_FILES:,} source files of this folder are indexed. "
                "Point 'path' at a smaller project folder for complete answers.")
    return ""


# ── Parser Implementations ────────────────────────────────────────

def parse_python_file(content: str) -> dict:
    try:
        tree = ast.parse(content)
    except SyntaxError as e:
        raise ValueError(f"Syntax error on line {e.lineno}: {e.msg}")
        
    visitor = PyVisitor()
    visitor.visit(tree)
    
    return {
        "symbols": visitor.symbols,
        "imports": visitor.imports,
        "references": visitor.references,
        "relations": visitor.relations
    }


def parse_js_file_with_node(full_path: str) -> dict:
    parser_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js_parser.cjs")
    
    if not os.path.exists(parser_path):
        raise FileNotFoundError(f"Subprocess parser script missing at {parser_path}")
        
    try:
        r = subprocess.run(
            ["node", parser_path, full_path, "100000"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=10.0
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("Node JS parser script exceeded 10.0s timeout limit")
    except FileNotFoundError:
        raise FileNotFoundError("Node.js runtime not found on host machine environment")
        
    if r.returncode != 0:
        err = r.stderr.strip() or r.stdout.strip() or "Unknown parser error"
        raise ValueError(err)
        
    out = r.stdout
    if len(out) > 5 * 1024 * 1024:
        raise ValueError("Subprocess output size exceeded 5MB threshold constraint")
        
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON decoder fail on JS parse data: {e}")


# ── Repository Intelligence Public APIs ───────────────────────────

_LANG_BY_EXT = {
    ".py": "Python", ".js": "JavaScript", ".cjs": "JavaScript", ".mjs": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
    ".cs": "C#", ".cpp": "C++", ".cc": "C++", ".cxx": "C++", ".c": "C", ".h": "C/C++", ".hpp": "C++",
    ".rb": "Ruby", ".php": "PHP", ".swift": "Swift", ".dart": "Dart", ".scala": "Scala", ".lua": "Lua",
    ".r": "R", ".sh": "Shell", ".ps1": "PowerShell", ".vue": "Vue", ".svelte": "Svelte",
}
_JS_FRAMEWORKS = (("next", "nextjs"), ("nuxt", "nuxt"), ("@angular/core", "angular"), ("svelte", "svelte"),
                  ("vue", "vue"), ("react", "react"), ("electron", "electron"), ("@nestjs/core", "nestjs"),
                  ("express", "express"), ("fastify", "fastify"), ("koa", "koa"))
_JS_TESTS = (("vitest", "vitest"), ("jest", "jest"), ("mocha", "mocha"), ("ava", "ava"),
             ("@playwright/test", "playwright"), ("cypress", "cypress"))
_PY_FRAMEWORKS = (("django", "django"), ("fastapi", "fastapi"), ("flask", "flask"), ("streamlit", "streamlit"),
                  ("starlette", "starlette"), ("tornado", "tornado"), ("aiohttp", "aiohttp"))


def _language_counts(root: Path, limit: int = 5000) -> dict:
    counts, seen = {}, 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in INDEX_SKIP_DIRS and not d.startswith(".")]
        for fname in files:
            lang = _LANG_BY_EXT.get(os.path.splitext(fname)[1].lower())
            if lang:
                counts[lang] = counts.get(lang, 0) + 1
            seen += 1
            if seen >= limit:
                return counts
    return counts


def _read_small(path: Path, limit: int = 200_000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def analyze_project(path: str = ".") -> dict:
    """Main language, framework, build tool, test runner and entry points (None if unknown)."""
    root = Path(path).resolve()
    counts = _language_counts(root)
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    info = {
        "language": ranked[0][0] if ranked else None,
        "languages": dict(ranked[:6]),
        "framework": None,
        "build": None,
        "tests": None,
        "entrypoints": [],
    }

    pkg = root / "package.json"
    if pkg.exists():
        try:
            data = json.loads(_read_small(pkg) or "{}")
        except ValueError:
            data = {}
        deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
        if not ranked or ranked[0][0] not in ("JavaScript", "TypeScript"):
            info["language"] = "TypeScript" if "typescript" in deps or (root / "tsconfig.json").exists() else "JavaScript"
        if (root / "pnpm-lock.yaml").exists() or (root / "pnpm-workspace.yaml").exists():
            info["build"] = "pnpm"
        elif (root / "yarn.lock").exists():
            info["build"] = "yarn"
        elif (root / "bun.lockb").exists() or (root / "bun.lock").exists():
            info["build"] = "bun"
        else:
            info["build"] = "npm"
        info["framework"] = next((name for dep, name in _JS_FRAMEWORKS if dep in deps), None)
        test_script = str((data.get("scripts") or {}).get("test", ""))
        info["tests"] = next((name for dep, name in _JS_TESTS if dep in deps), None) or (
            "node --test" if "node --test" in test_script else (test_script or None))
        main = data.get("main")
        if isinstance(main, str):
            info["entrypoints"].append(main)
        bins = data.get("bin")
        if isinstance(bins, str):
            info["entrypoints"].append(bins)
        elif isinstance(bins, dict):
            info["entrypoints"].extend(str(v) for v in bins.values())

    py_meta = "".join(_read_small(root / f) for f in ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile"))
    if py_meta:
        if not pkg.exists():
            info["language"] = "Python"
            info["build"] = ("poetry" if "[tool.poetry]" in py_meta else
                             "uv" if (root / "uv.lock").exists() else
                             "pipenv" if (root / "Pipfile").exists() else "pip")
        lower = py_meta.lower()
        info["framework"] = info["framework"] or next(
            (name for dep, name in _PY_FRAMEWORKS if re.search(rf"(?<![\w-]){re.escape(dep)}(?![\w-])", lower)), None)
        if not info["tests"]:
            info["tests"] = "pytest" if "pytest" in lower or (root / "pytest.ini").exists() or (root / "conftest.py").exists() else (
                "unittest" if (root / "tests").is_dir() else None)
        for entry in ("manage.py", "main.py", "app.py", "__main__.py"):
            if (root / entry).exists():
                info["entrypoints"].append(entry)

    if (root / "Cargo.toml").exists():
        info.update(language="Rust", build="cargo", tests="cargo test")
        if (root / "src" / "main.rs").exists():
            info["entrypoints"].append("src/main.rs")
    elif (root / "go.mod").exists():
        info.update(language="Go", build="go", tests="go test")
    elif (root / "pom.xml").exists():
        info.update(language=info["language"] or "Java", build="maven", tests="mvn test")
    elif (root / "build.gradle").exists() or (root / "build.gradle.kts").exists():
        info.update(language=info["language"] or "Java/Kotlin", build="gradle", tests="gradle test")

    info["entrypoints"] = list(dict.fromkeys(info["entrypoints"]))
    return info


def repo_status(path: str = ".") -> dict:
    repo = get_repo_index(path)
    conn = repo.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM files;")
        files_cnt = cur.fetchone()[0]
        
        cur.execute("SELECT COUNT(*) FROM symbols;")
        symbols_cnt = cur.fetchone()[0]
        
        return {
            "indexed": files_cnt > 0,
            "files": files_cnt,
            "symbols": symbols_cnt,
            "is_indexing": repo._is_indexing_active
        }
    except Exception:
        return {"indexed": False, "files": 0, "symbols": 0, "is_indexing": False}


def repo_health(path: str = ".") -> dict:
    repo = get_repo_index(path)
    conn = repo.get_db_connection()
    try:
        cur = conn.cursor()
        # Verify metadata table readability
        cur.execute("SELECT schema_version FROM metadata LIMIT 1;")
        ver = cur.fetchone()[0]
        
        cur.execute("SELECT COUNT(*) FROM parse_errors;")
        errors_cnt = cur.fetchone()[0]
        
        cur.execute("SELECT files.path, parse_errors.error FROM parse_errors JOIN files ON parse_errors.file_id = files.id LIMIT 10;")
        broken_files = [{"path": row[0], "error": row[1]} for row in cur.fetchall()]
        
        return {
            "db_ok": ver == SCHEMA_VERSION,
            "is_indexing": repo._is_indexing_active,
            "active_generation": repo.current_generation,
            "last_successful_index": repo.last_successful_index,
            "last_error_count": repo.last_error_count,
            "last_index_duration_ms": repo.last_index_duration_ms,
            "last_indexed_files": repo.last_indexed_files,
            "last_rebuild_at": repo.last_rebuild_at,
            "parse_errors": errors_cnt,
            "broken_files": broken_files
        }
    except Exception as e:
        return {
            "db_ok": False,
            "is_indexing": False,
            "active_generation": 0,
            "last_error": str(e)
        }


def find_definition(symbol: str, path: str = ".") -> str:
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT s.name, s.fully_qualified_name, s.type, s.start_line, s.end_line, s.signature, f.path 
            FROM symbols s JOIN files f ON s.file_id = f.id 
            WHERE s.name = ? OR s.fully_qualified_name = ?;""",
            (symbol, symbol)
        )
        rows = cur.fetchall()
        if not rows:
            return f"Symbol '{symbol}' definition not found in repository."
            
        res = []
        for r in rows:
            res.append(
                f"- Symbol: {r[0]} ({r[2]})\n"
                f"  FQN: {r[1]}\n"
                f"  File: {r[6]}\n"
                f"  Lines: {r[3]}-{r[4]}\n"
                f"  Signature: {r[5]}"
            )
        return "\n".join(res)
    except Exception as e:
        return f"Error looking up definition for '{symbol}': {e}"


def find_references(symbol: str, path: str = ".") -> str:
    """Find references matching target symbol semantically."""
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    
    # 1. Fetch defining FQNs and parent packages
    defining_fqns = set()
    defining_names = set()
    defining_modules = set()
    try:
        cur = conn.cursor()
        cur.execute("SELECT name, fully_qualified_name, file_id FROM symbols WHERE name = ? OR fully_qualified_name = ?;", (symbol, symbol))
        for rname, rfqn, fid in cur.fetchall():
            defining_names.add(rname)
            defining_fqns.add(rfqn)
            # Find module name by stripping symbol name
            parts = rfqn.split('.')
            if len(parts) > 1:
                defining_modules.add(".".join(parts[:-1]))
    except Exception:
        pass
        
    if not defining_names:
        defining_names.add(symbol)
        defining_fqns.add(symbol)

    try:
        cur = conn.cursor()
        # Find raw reference matches
        placeholders = ",".join("?" for _ in defining_names)
        query = f"""
            SELECT r.symbol_name, r.fully_qualified_name, r.line, r.column, r.kind, f.path, f.id
            FROM "references" r JOIN files f ON r.file_id = f.id
            WHERE r.symbol_name IN ({placeholders});
        """
        cur.execute(query, list(defining_names))
        rows = cur.fetchall()
        
        if not rows:
            return f"No references found for '{symbol}'."
            
        valid_refs = []
        def_files = _defining_files(cur, symbol)
        for rname, rfqn, line, col, kind, fpath, fid in rows:
            # Semantic filter: check if this file defines or imports the target symbol FQN
            is_valid = False
            
            # Check 1: If file defines the target symbol (local reference)
            cur.execute("SELECT id FROM symbols WHERE file_id = ? AND fully_qualified_name IN ({});".format(
                ",".join("?" for _ in defining_fqns)
            ), [fid] + list(defining_fqns))
            if cur.fetchone():
                is_valid = True
                
            # Check 2: Check if this file imports the symbol module
            if not is_valid:
                cur.execute("SELECT module_path FROM imports WHERE file_id = ? AND symbol_name = ?;", (fid, rname))
                for imp_row in cur.fetchall():
                    imp_module = imp_row[0]
                    if (imp_module in defining_modules or any(fqn.startswith(imp_module) for fqn in defining_fqns)
                            or _import_refers_to(imp_module, def_files)):
                        is_valid = True
                        break
                        
            # Check 3: If no imports or declarations are found in python/JS, we allow it as a low-confidence reference
            name_only = False
            if not is_valid:
                # If there are no other symbols with the same name, or we fall back
                cur.execute("SELECT COUNT(*) FROM symbols WHERE name = ?;", (rname,))
                if cur.fetchone()[0] <= 1:
                    is_valid = True  # single globally unique name matches
                    name_only = True

            if is_valid:
                valid_refs.append(
                    f"  - {fpath}:{line}:{col} | Kind: {kind}"
                    + (" | same name only (may be something else)" if name_only else "")
                )
                
        if not valid_refs:
            return f"No semantic references found for '{symbol}'."
            
        return f"Found {len(valid_refs)} references for '{symbol}':\n" + "\n".join(valid_refs)
    except Exception as e:
        return f"Error scanning references for '{symbol}': {e}"


def get_impacted_files(file_path: str, path: str = ".") -> list:
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    try:
        cur = conn.cursor()
        # Clean relative path format
        file_path = file_path.replace("\\", "/").lstrip("./").lstrip("../")
        # Require path-component boundary on suffix match to prevent false myutils.py match.
        cur.execute(
            "SELECT id FROM files WHERE path = ? OR path LIKE ? OR path LIKE ? LIMIT 1;",
            (file_path, f"%/{file_path}", f"%\\{file_path}"),
        )
        row = cur.fetchone()
        if not row:
            return []
            
        start_id = row[0]
        
        # Traverse dependencies breadth-first (up to 4 levels deep)
        visited = {start_id}
        queue = [start_id]
        impacted_paths = []
        
        for _ in range(4):
            next_queue = []
            for fid in queue:
                cur.execute(
                    "SELECT caller_file_id, f.path FROM dependencies d JOIN files f ON d.caller_file_id = f.id WHERE d.callee_file_id = ?;",
                    (fid,)
                )
                for caller_id, caller_path in cur.fetchall():
                    if caller_id not in visited:
                        visited.add(caller_id)
                        next_queue.append(caller_id)
                        impacted_paths.append(caller_path)
            if not next_queue:
                break
            queue = next_queue
            
        return list(set(impacted_paths))
    except Exception:
        return []


def get_impacted_tests(file_path: str, path: str = ".") -> list:
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    
    # 1. Resolve impacted dependents
    impacted_files = get_impacted_files(file_path, path)
    impacted_files.append(file_path.replace("\\", "/"))
    
    test_files = []
    try:
        cur = conn.cursor()
        cur.execute("SELECT path FROM files;")
        all_files_info = [(os.path.basename(row[0]), row[0]) for row in cur.fetchall()]
        
        for f in impacted_files:
            clean_f = f.lstrip("./").lstrip("../")
            base = os.path.splitext(os.path.basename(clean_f))[0]
            
            target_filenames = {
                f"test_{base}.py",
                f"{base}_test.py",
                f"{base}.test.js",
                f"{base}.test.ts",
                f"{base}.spec.js",
                f"{base}.spec.ts"
            }
            
            for p_base, p in all_files_info:
                if p_base in target_filenames:
                    test_files.append(p)
                    
        return list(set(test_files))
    except Exception:
        return []

def _module_names(file_path: str) -> set:
    """Import names for a file: pkg/sub/mod.py -> pkg.sub.mod, sub.mod, mod (dotted or slashed)."""
    rel = file_path.replace("\\", "/")
    stem = re.sub(r"\.(py|pyi|js|jsx|mjs|cjs|ts|tsx)$", "", rel)
    if stem.endswith("/__init__") or stem.endswith("/index"):
        stem = stem.rsplit("/", 1)[0]
    parts = [p for p in stem.split("/") if p]
    names = set()
    for i in range(len(parts)):
        tail = parts[i:]
        names.add(".".join(tail))
        names.add("/".join(tail))
    return names


def _import_refers_to(imp_module: str, defining_files: set) -> bool:
    """True when an import's module path points at one of the defining files."""
    mod = (imp_module or "").replace("\\", "/").strip()
    mod = re.sub(r"^(\./|\.\./)+", "", mod).lstrip(".")
    mod = re.sub(r"\.(py|js|jsx|mjs|cjs|ts|tsx)$", "", mod)
    if not mod:
        return False
    return any(mod in _module_names(f) for f in defining_files)


def _defining_files(cur, symbol: str) -> set:
    try:
        cur.execute("""SELECT DISTINCT f.path FROM symbols s JOIN files f ON s.file_id = f.id
                       WHERE s.name = ? OR s.fully_qualified_name = ?;""", (symbol, symbol))
        return {row[0] for row in cur.fetchall()}
    except Exception:
        return set()


def find_callers(symbol: str, path: str = ".") -> list:
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    callers = []
    
    defining_fqns = set()
    defining_names = set()
    defining_modules = set()
    try:
        cur = conn.cursor()
        cur.execute("SELECT name, fully_qualified_name FROM symbols WHERE name = ? OR fully_qualified_name = ?;", (symbol, symbol))
        for rname, rfqn in cur.fetchall():
            defining_names.add(rname)
            defining_fqns.add(rfqn)
            parts = rfqn.split('.')
            if len(parts) > 1:
                defining_modules.add(".".join(parts[:-1]))
    except Exception:
        pass
        
    if not defining_names:
        defining_names.add(symbol)
        defining_fqns.add(symbol)

    try:
        cur = conn.cursor()
        placeholders = ",".join("?" for _ in defining_names)
        
        # 1. Look up inherits from relations table
        query_inherits = f"""
            SELECT s.name, s.fully_qualified_name, s.start_line, f.path, f.id
            FROM relations r
            JOIN symbols s ON r.source_symbol_id = s.id
            JOIN symbols target ON r.target_symbol_id = target.id
            JOIN files f ON s.file_id = f.id
            WHERE target.fully_qualified_name IN ({",".join("?" for _ in defining_fqns)})
               OR target.name IN ({placeholders});
        """
        params = list(defining_fqns) + list(defining_names)
        cur.execute(query_inherits, params)
        for rname, rfqn, line, fpath, fid in cur.fetchall():
            context = ""
            full_abs_path = os.path.abspath(os.path.join(repo.workspace_path, fpath))
            try:
                if os.path.exists(full_abs_path):
                    with open(full_abs_path, "r", encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                        if 1 <= line <= len(lines):
                            context = lines[line - 1].strip()
            except Exception:
                pass
            callers.append({
                "file": fpath,
                "line": line,
                "column": 0,
                "context": context,
                "kind": "inherit"
            })
            
        # 2. Look up imports from imports table
        query_imports = f"""
            SELECT i.line_number, i.module_path, f.path
            FROM imports i
            JOIN files f ON i.file_id = f.id
            WHERE i.symbol_name IN ({placeholders})
               OR i.module_path IN ({placeholders});
        """
        params_imports = list(defining_names) + list(defining_names)
        cur.execute(query_imports, params_imports)
        for line, mod_path, fpath in cur.fetchall():
            context = ""
            full_abs_path = os.path.abspath(os.path.join(repo.workspace_path, fpath))
            try:
                if os.path.exists(full_abs_path):
                    with open(full_abs_path, "r", encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                        if 1 <= line <= len(lines):
                            context = lines[line - 1].strip()
            except Exception:
                pass
            callers.append({
                "file": fpath,
                "line": line,
                "column": 0,
                "context": context,
                "kind": "import"
            })
            
        # 3. Look up calls/names from references table
        query_calls = f"""
            SELECT r.symbol_name, r.fully_qualified_name, r.line, r.column, r.kind, f.path, f.id
            FROM "references" r JOIN files f ON r.file_id = f.id
            WHERE r.symbol_name IN ({placeholders});
        """
        cur.execute(query_calls, list(defining_names))
        rows = cur.fetchall()
        def_files = _defining_files(cur, symbol)
        for rname, rfqn, line, col, kind, fpath, fid in rows:
            is_valid = False
            confidence = "certain"
            cur.execute("SELECT id FROM symbols WHERE file_id = ? AND fully_qualified_name IN ({});".format(
                ",".join("?" for _ in defining_fqns)
            ), [fid] + list(defining_fqns))
            if cur.fetchone():
                is_valid = True

            if not is_valid:
                cur.execute("SELECT module_path FROM imports WHERE file_id = ? AND symbol_name = ?;", (fid, rname))
                for imp_row in cur.fetchall():
                    imp_module = imp_row[0]
                    if (imp_module in defining_modules or any(fqn.startswith(imp_module) for fqn in defining_fqns)
                            or _import_refers_to(imp_module, def_files)):
                        is_valid = True
                        break

            if not is_valid:
                # Unconfirmed same-name reference: listed as a possible caller only.
                cur.execute("SELECT COUNT(*) FROM symbols WHERE name = ?;", (rname,))
                if cur.fetchone()[0] <= 1:
                    is_valid = True
                    confidence = "possible"

            if is_valid:
                context = ""
                full_abs_path = os.path.abspath(os.path.join(repo.workspace_path, fpath))
                try:
                    if os.path.exists(full_abs_path):
                        with open(full_abs_path, "r", encoding="utf-8", errors="replace") as f:
                            lines = f.readlines()
                            if 1 <= line <= len(lines):
                                context = lines[line - 1].strip()
                except Exception:
                    pass
                callers.append({
                    "file": fpath,
                    "line": line,
                    "column": col,
                    "context": context,
                    "kind": "call",
                    "ref_kind": kind,
                    "confidence": confidence,
                })
                
        seen = set()
        dedup_callers = []
        for c in callers:
            key = (c["file"], c["line"], c["column"], c["kind"])
            if key not in seen:
                seen.add(key)
                dedup_callers.append(c)
                
        dedup_callers.sort(key=lambda x: (x["file"], x["line"], x["column"]))
        return dedup_callers
    except Exception as e:
        logging.warning(f"Error executing find_callers: {e}")
        return []

def find_implementations(symbol: str, path: str = ".") -> list:
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    
    defining_fqns = set()
    try:
        cur = conn.cursor()
        cur.execute("SELECT fully_qualified_name FROM symbols WHERE (name = ? OR fully_qualified_name = ?) AND type = 'class';", (symbol, symbol))
        for row in cur.fetchall():
            defining_fqns.add(row[0])
    except Exception:
        pass
        
    if not defining_fqns:
        defining_fqns.add(symbol)
        
    implementations = []
    visited = set()
    
    def recurse(target_fqn_or_name):
        if target_fqn_or_name in visited:
            return
        visited.add(target_fqn_or_name)
        
        try:
            cur = conn.cursor()
            cur.execute(
                """SELECT s.name, s.fully_qualified_name, s.type, s.start_line, s.end_line, s.signature, f.path
                FROM relations r
                JOIN symbols s ON r.source_symbol_id = s.id
                JOIN symbols target ON r.target_symbol_id = target.id
                JOIN files f ON s.file_id = f.id
                WHERE r.relation_type = 'inherits' AND (target.fully_qualified_name = ? OR target.name = ?);""",
                (target_fqn_or_name, target_fqn_or_name)
            )
            rows = cur.fetchall()
            for rname, rfqn, rtype, start_line, end_line, signature, fpath in rows:
                impl_entry = {
                    "name": rname,
                    "fully_qualified_name": rfqn,
                    "type": rtype,
                    "file": fpath,
                    "lines": f"{start_line}-{end_line}",
                    "signature": signature
                }
                if impl_entry not in implementations:
                    implementations.append(impl_entry)
                recurse(rfqn)
                recurse(rname)
        except Exception as e:
            logging.warning(f"Error in recurse implementation: {e}")
            
    for fqn in defining_fqns:
        recurse(fqn)
        
    return implementations

def locate_definition_column(line_content: str, symbol_name: str, symbol_type: str) -> int:
    matches = [m.start() for m in re.finditer(r'\b' + re.escape(symbol_name) + r'\b', line_content)]
    if not matches:
        return -1
    if len(matches) == 1:
        return matches[0]
    for m_idx in matches:
        preceding = line_content[:m_idx].rstrip()
        if symbol_type == "class" and preceding.endswith("class"):
            return m_idx
        elif symbol_type == "function" and (preceding.endswith("def") or preceding.endswith("function") or preceding.endswith("async def") or preceding.endswith("async function") or preceding.endswith("const") or preceding.endswith("let") or preceding.endswith("var")):
            return m_idx
    return matches[0]

_JS_LIKE = (".js", ".mjs", ".cjs", ".jsx")


def _receiver_before(line: str, col: int) -> str:
    """The expression in front of `.name` at `col` ('self', 'cls', 'Foo', 'super()', 'obj'...)."""
    head = line[:col].rstrip()
    if not head.endswith("."):
        return ""
    head = head[:-1].rstrip()
    m = re.search(r"(super\(\s*\)|[A-Za-z_$][\w$]*)$", head)
    return m.group(1) if m else head[-20:]


def rename_symbol(old_fqn: str, new_name: str, path: str = ".", dry_run: bool = True, file: str = None) -> dict:
    """Renames a symbol where it certainly refers to it; same-name matches are only listed."""
    from . import file_ops

    if not re.fullmatch(r"[A-Za-z_$][\w$]*", new_name or ""):
        return {"status": "error", "message": f"'{new_name}' is not a valid name."}
    repo = ensure_index(path)
    conn = repo.get_db_connection()

    definitions = []
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT s.name, s.type, s.start_line, f.path, f.id, s.end_line
            FROM symbols s JOIN files f ON s.file_id = f.id
            WHERE s.fully_qualified_name = ?;""",
            (old_fqn,)
        )
        definitions = cur.fetchall()
    except Exception:
        pass

    if not definitions:
        return {"status": "error", "message": f"Symbol '{old_fqn}' not found in index."}
    if file:
        want = file.replace("\\", "/").lstrip("/")
        definitions = [d for d in definitions if d[3].replace("\\", "/") == want or d[3].replace("\\", "/").endswith("/" + want)]
        if not definitions:
            return {"status": "error", "message": f"'{old_fqn}' is not defined in {file}."}
    def_files = sorted({d[3] for d in definitions})
    if len(def_files) > 1:
        return {"status": "error", "message": (
            f"'{old_fqn}' is defined in {len(def_files)} files ({', '.join(def_files[:6])}). "
            "These are separate symbols; give file= to say which one to rename.")}

    target_name = definitions[0][0]
    if new_name == target_name:
        return {"status": "error", "message": "The new name is the same as the old one."}
    def_file = def_files[0]
    parts = old_fqn.split(".")
    owner_class = None
    owner_range = None
    if len(parts) > 1:
        try:
            cur.execute("""SELECT s.name, s.start_line, s.end_line FROM symbols s JOIN files f ON s.file_id = f.id
                           WHERE s.fully_qualified_name = ? AND f.path = ? AND s.type = 'class';""",
                        (".".join(parts[:-1]), def_file))
            row = cur.fetchone()
            if row:
                owner_class, owner_range = row[0], (row[1], row[2])
        except Exception:
            pass

    usages = []
    try:
        usages = find_callers(old_fqn, path)
    except Exception as e:
        logging.warning(f"Error resolving usages for rename: {e}")

    file_edits: dict = {}
    skipped = []
    for rname, rtype, line, fpath, fid, end_line in definitions:
        file_edits.setdefault(fpath, set()).add((line, -1, rtype, "def"))

    for u in usages:
        if u.get("confidence", "certain") != "certain":
            skipped.append(f"{u['file']}:{u['line']}  {u.get('context', '')}")
            continue
        if u["kind"] in ("call", "import", "inherit"):
            file_edits.setdefault(u["file"], set()).add((u["line"], u["column"], u["kind"], u.get("ref_kind") or "usage"))

    modified = {}
    loaded = {}
    previews = {}

    try:
        for rel_path, edits in file_edits.items():
            abs_path = os.path.abspath(os.path.join(repo.workspace_path, rel_path))
            if not os.path.exists(abs_path):
                continue
            info = file_ops._load(abs_path)
            loaded[abs_path] = info
            content = info.text
            lines = content.splitlines(keepends=True)

            positions = set()
            for line_idx, col_idx, kind, ref_kind in edits:
                if not (1 <= line_idx <= len(lines)):
                    continue
                line_content = lines[line_idx - 1]
                if ref_kind == "def":
                    col_idx = locate_definition_column(line_content, target_name, kind)
                elif kind in ("import", "inherit"):
                    match = re.search(r'\b' + re.escape(target_name) + r'\b', line_content)
                    col_idx = match.start() if match else -1
                elif ref_kind == "attribute":
                    # obj.name counts only for self/cls inside the class, the class itself or super().
                    receiver = _receiver_before(line_content, col_idx)
                    inside_owner = (rel_path == def_file and owner_range is not None
                                    and owner_range[0] <= line_idx <= owner_range[1])
                    ok = (receiver in ("self", "cls", "this") and inside_owner) or \
                         (owner_class is not None and receiver == owner_class) or \
                         (receiver.startswith("super(") and inside_owner) or \
                         (owner_class is None and receiver == "")
                    if not ok:
                        skipped.append(f"{rel_path}:{line_idx}  {line_content.strip()}")
                        continue
                elif ref_kind == "name" and owner_class is not None:
                    # A bare name cannot refer to a method.
                    continue
                if col_idx is None or col_idx < 0:
                    continue
                if line_content[col_idx:col_idx + len(target_name)] != target_name:
                    continue
                positions.add((line_idx, col_idx))

            if not positions:
                continue
            changed_lines = {}
            # Right to left, each position once: a spot may be both a usage and an import.
            for line_idx, col_idx in sorted(positions, key=lambda x: (-x[0], -x[1])):
                line_str = lines[line_idx - 1]
                changed_lines.setdefault(line_idx, line_str.rstrip("\n"))
                lines[line_idx - 1] = line_str[:col_idx] + new_name + line_str[col_idx + len(target_name):]
            modified_content = "".join(lines)

            try:
                if abs_path.endswith(".py"):
                    ast.parse(modified_content)
                elif abs_path.endswith(_JS_LIKE):
                    import tempfile
                    with tempfile.NamedTemporaryFile(suffix=".js", delete=False) as tmp_file:
                        tmp_file.write(modified_content.encode("utf-8"))
                        tmp_name = tmp_file.name
                    try:
                        parse_js_file_with_node(tmp_name)
                    finally:
                        try:
                            os.remove(tmp_name)
                        except OSError:
                            pass
            except Exception as e:
                return {"status": "error",
                        "message": f"The rename would break '{rel_path}' ({e}). Nothing was changed."}

            modified[abs_path] = modified_content
            new_lines = modified_content.splitlines()
            previews[os.path.relpath(abs_path, repo.workspace_path).replace("\\", "/")] = [
                f"{n}: {old.strip()}  →  {new_lines[n - 1].strip()}" for n, old in sorted(changed_lines.items())
                if n - 1 < len(new_lines)
            ]

        result_extra = {}
        if skipped:
            result_extra["not_changed"] = {
                "note": "These only share the name, so they were left alone. Check them; "
                        "change any that do refer to this symbol with edit_file.",
                "places": sorted(set(skipped))[:50],
            }

        if dry_run:
            return {
                "status": "success",
                "message": f"Preview: {sum(len(v) for v in previews.values())} line(s) in "
                           f"{len(previews)} file(s) would change. Syntax check passed.",
                "changes": previews,
                **result_extra,
            }

        written = []
        try:
            for abs_path, new_content in modified.items():
                with file_ops._file_lock(abs_path):
                    with open(abs_path, "rb") as f:
                        original_bytes = f.read()
                    file_ops._save(abs_path, loaded[abs_path], new_content)
                written.append((abs_path, original_bytes))
        except Exception as e:
            for abs_path, original_bytes in written:
                try:
                    file_ops._atomic_write(abs_path, original_bytes)
                except Exception:
                    pass
            return {"status": "error", "message": f"Rename failed, so every file was put back: {e}"}

        try:
            repo.index_workspace()
        except Exception:
            pass

        return {
            "status": "success",
            "message": f"Renamed '{target_name}' to '{new_name}'.",
            "renamed_files": sorted(previews.keys()),
            "changes": previews,
            **result_extra,
        }
    except Exception as e:
        return {"status": "error", "message": f"Rename failed during execution: {e}"}

def generate_local_summary_for_file(content: str, rel_path: str) -> dict:
    symbols = []
    imports = []
    purpose = f"Code module for {os.path.basename(rel_path)}"
    
    try:
        if rel_path.endswith(".py"):
            data = parse_python_file(content)
            symbols = [f"{s['type']} {s['name']}" for s in data.get("symbols", []) if "." not in s["fully_qualified_name"]]
            imports = list({imp["module_path"] for imp in data.get("imports", [])})
            tree = ast.parse(content)
            doc = ast.get_docstring(tree)
            if doc:
                purpose = doc.split('\n')[0].strip()
    except Exception:
        pass
        
    return {
        "purpose": purpose,
        "exports": symbols[:15],
        "entrypoints": [],
        "dependencies": imports[:10],
        "important_files": [],
        "notes": f"File size: {len(content)} bytes"
    }

def generate_local_summary_for_directory(conn, dir_path: str, workspace_path: str) -> dict:
    cur = conn.cursor()
    cur.execute("SELECT path, hash FROM files WHERE path LIKE ? AND path NOT LIKE ?;", (f"{dir_path}/%", f"{dir_path}/%/%"))
    child_files = cur.fetchall()
    if dir_path == '.':
        cur.execute("SELECT path, hash FROM files WHERE path NOT LIKE '%/%';")
        child_files = cur.fetchall()
        
    cur.execute("SELECT path, summary FROM modules WHERE parent_id = (SELECT id FROM modules WHERE path = ?);", (dir_path,))
    child_dirs = cur.fetchall()
    
    exports = []
    for fpath, _ in child_files:
        exports.append(f"file:{os.path.basename(fpath)}")
    for dpath, _ in child_dirs:
        exports.append(f"dir:{os.path.basename(dpath)}")
        
    return {
        "purpose": f"Directory container for {dir_path}",
        "exports": exports[:15],
        "entrypoints": [],
        "dependencies": [],
        "important_files": [fpath for fpath, _ in child_files[:3]],
        "notes": f"Contains {len(child_files)} files and {len(child_dirs)} directories."
    }

def generate_hierarchical_summaries(path: str = ".") -> dict:
    """Generate structured summaries for all dirty directories and files, caching results in DB."""
    repo = get_repo_index(path)
    conn = repo.get_db_connection()
    
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, path FROM modules WHERE dirty = 1 OR summary IS NULL;")
        dirty_modules = cur.fetchall()
        
        updated_count = 0
        for mid, mpath in dirty_modules:
            cur.execute("SELECT id FROM files WHERE path = ?;", (mpath,))
            file_row = cur.fetchone()
            
            if file_row:
                abs_path = os.path.abspath(os.path.join(repo.workspace_path, mpath))
                if os.path.exists(abs_path):
                    try:
                        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                            content = f.read()
                        summary_dict = generate_local_summary_for_file(content, mpath)
                    except Exception:
                        summary_dict = {
                            "purpose": f"Error reading file {mpath}",
                            "exports": [],
                            "entrypoints": [],
                            "dependencies": [],
                            "important_files": [],
                            "notes": ""
                        }
                else:
                    summary_dict = {
                        "purpose": f"File {mpath} not found on disk",
                        "exports": [],
                        "entrypoints": [],
                        "dependencies": [],
                        "important_files": [],
                        "notes": ""
                    }
            else:
                summary_dict = generate_local_summary_for_directory(conn, mpath, repo.workspace_path)
                
            summary_json = json.dumps(summary_dict)
            with repo._db_write_lock:
                with conn:
                    cur.execute(
                        "UPDATE modules SET summary = ?, dirty = 0 WHERE id = ?;",
                        (summary_json, mid)
                    )
            updated_count += 1
            
        return {"status": "success", "message": f"Successfully regenerated {updated_count} summaries."}
    except Exception as e:
        return {"status": "error", "message": f"Summaries generation failed: {e}"}

def compress_context(seed_files: list, path: str = ".", max_tokens: int = 100000) -> str:
    repo = ensure_index(path)
    conn = repo.get_db_connection()
    
    seed_paths = [sf.replace("\\", "/").lstrip("./").lstrip("../") for sf in seed_files]
    
    try:
        cur = conn.cursor()
        generate_hierarchical_summaries(path)
        
        cur.execute("SELECT id, path, mtime, hash FROM files;")
        all_files = cur.fetchall()
        if not all_files:
            return "Repository index is empty. No context could be generated."
            
        file_map = {row[1]: (row[0], row[2], row[3]) for row in all_files}
        
        distance_map = {}
        for sf in seed_paths:
            if sf in file_map:
                distance_map[file_map[sf][0]] = 0
                
        queue = [file_map[sf][0] for sf in seed_paths if sf in file_map]
        visited = set(queue)
        
        while queue:
            curr_id = queue.pop(0)
            curr_dist = distance_map[curr_id]
            
            cur.execute("SELECT callee_file_id FROM dependencies WHERE caller_file_id = ?;", (curr_id,))
            for (callee_id,) in cur.fetchall():
                if callee_id not in visited:
                    visited.add(callee_id)
                    distance_map[callee_id] = curr_dist + 1
                    queue.append(callee_id)
                    
            cur.execute("SELECT caller_file_id FROM dependencies WHERE callee_file_id = ?;", (curr_id,))
            for (caller_id,) in cur.fetchall():
                if caller_id not in visited:
                    visited.add(caller_id)
                    distance_map[caller_id] = curr_dist + 1
                    queue.append(caller_id)
                    
        mtimes = [row[2] for row in all_files]
        min_mtime = min(mtimes) if mtimes else 0
        max_mtime = max(mtimes) if mtimes else 0
        mtime_range = max_mtime - min_mtime
        if mtime_range == 0:
            mtime_range = 1.0
            
        ref_counts = {}
        for fid, fpath, _, _ in all_files:
            cur.execute("SELECT COUNT(*) FROM \"references\" WHERE file_id = ?;", (fid,))
            ref_counts[fid] = cur.fetchone()[0]
            
        max_ref = max(ref_counts.values()) if ref_counts else 0
        if max_ref == 0:
            max_ref = 1.0
            
        scored_files = []
        for fid, fpath, mtime, fhash in all_files:
            dist = distance_map.get(fid, 10.0)
            dist_score = max(0.0, 1.0 - (dist * 0.25))
            
            rec_score = (mtime - min_mtime) / mtime_range
            ref_score = ref_counts.get(fid, 0) / max_ref
            
            total_score = 0.5 * dist_score + 0.3 * rec_score + 0.2 * ref_score
            scored_files.append((fid, fpath, fhash, total_score))
            
        scored_files.sort(key=lambda x: -x[3])
        
        context_parts = []
        current_chars = 0
        char_limit = max_tokens * 4
        
        for sf in seed_paths:
            if sf in file_map:
                fid, mtime, fhash = file_map[sf]
                abs_path = os.path.abspath(os.path.join(repo.workspace_path, sf))
                if os.path.exists(abs_path):
                    try:
                        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                            content = f.read()
                        payload = f"=== SEED FILE: {sf} ===\n{content}\n\n"
                        context_parts.append(payload)
                        current_chars += len(payload)
                    except Exception:
                        pass
                        
        min_info_score = 0.2
        for fid, fpath, fhash, score in scored_files:
            if fpath in seed_paths:
                continue
            if score < min_info_score:
                continue
            if current_chars >= char_limit:
                break
                
            cur.execute(
                """SELECT file_hash, summary_schema_version, compression_version, compressed_payload
                FROM dependency_pack_cache WHERE file_id = ?;""",
                (fid,)
            )
            row = cur.fetchone()
            if row and row[0] == fhash and row[1] == SUMMARY_SCHEMA_VERSION and row[2] == COMPRESSION_VERSION:
                payload = row[3]
            else:
                cur.execute("SELECT summary FROM modules WHERE path = ?;", (fpath,))
                sum_row = cur.fetchone()
                summary_data = json.loads(sum_row[0]) if sum_row and sum_row[0] else {}
                
                cur.execute("SELECT signature FROM symbols WHERE file_id = ?;", (fid,))
                sigs = [r[0] for r in cur.fetchall() if r[0]]
                
                payload = (
                    f"=== DEPENDENCY FILE: {fpath} ===\n"
                    f"Purpose: {summary_data.get('purpose', '')}\n"
                    f"Exports:\n" + "\n".join(f"  - {s}" for s in summary_data.get('exports', [])) + "\n"
                    f"Signatures:\n" + "\n".join(f"  {s}" for s in sigs) + "\n\n"
                )
                
                with repo._db_write_lock:
                    with conn:
                        cur.execute(
                            """INSERT OR REPLACE INTO dependency_pack_cache 
                            (file_id, file_hash, summary_schema_version, compression_version, compressed_payload)
                            VALUES (?, ?, ?, ?, ?);""",
                            (fid, fhash, SUMMARY_SCHEMA_VERSION, COMPRESSION_VERSION, payload)
                        )
                        
            context_parts.append(payload)
            current_chars += len(payload)
            
        return "".join(context_parts)
    except Exception as e:
        return f"Error compressing context: {e}"

def _eval_test_run(res) -> tuple:
    """Evaluate test run results using structured counts and exit code to prevent substring matching errors."""
    combined = (res.stdout or "") + "\n" + (res.stderr or "")
    m_pass = re.search(r'(\d+)\s+passed', combined)
    m_fail = re.search(r'(\d+)\s+(?:failed|errors?)\b', combined)
    passed = int(m_pass.group(1)) if m_pass else 0
    failures = int(m_fail.group(1)) if m_fail else 0
    if not m_pass and not m_fail:
        # No structured counts in the output — fall back to the exit code.
        passed, failures = (1, 0) if res.returncode == 0 else (0, 1)
    elif res.returncode != 0 and failures == 0:
        # Runner reported passes but still exited non-zero (collection error,
        # teardown failure, etc.) — treat as a failure so a broken run is never
        # called "fixed".
        failures = 1
    return passed, failures


def _syntax_problem(path: str, content: str):
    """Short syntax-error description, or None (also for unsupported languages)."""
    low = path.lower()
    try:
        if low.endswith(".py"):
            compile(content, path, "exec")
        elif low.endswith(".json"):
            json.loads(content)
        elif low.endswith((".js", ".mjs", ".cjs", ".jsx")):
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".js", delete=False) as tmp_file:
                tmp_file.write(content.encode("utf-8"))
                tmp_name = tmp_file.name
            try:
                parse_js_file_with_node(tmp_name)
            except FileNotFoundError:
                return None  # Node.js is not installed
            finally:
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
    except (SyntaxError, ValueError) as e:
        return str(e)[:300] or type(e).__name__
    except Exception:
        return None
    return None


def _parse_edit_markers(edit_instruction: str) -> list:
    pairs = []
    for part in edit_instruction.split("<<<old<<<")[1:]:
        if "===new===" not in part:
            continue
        old, rest = part.split("===new===", 1)
        new = rest.split(">>>end>>>", 1)[0]
        pairs.append((old.replace("\r\n", "\n").replace("\r", "\n"), new.replace("\r\n", "\n").replace("\r", "\n")))
    return pairs


def autonomous_repair_loop(file_path: str, edit_instruction: str, test_command: str, path: str = ".",
                           max_iterations: int = 1, run_tests=None, timeout: float = 300) -> dict:
    """Applies '<<<old<<< ... ===new=== ... >>>end>>>' edits; keeps them unless the tests get worse."""
    from . import file_ops
    from ..system import proc_tree

    root = os.path.abspath(path or ".")
    abs_file_path = os.path.abspath(file_path if os.path.isabs(file_path) else os.path.join(root, file_path))
    base = {"fixed": False, "changed": False, "kept": False, "file": abs_file_path,
            "tests_passed": 0, "lint_errors": 0, "iterations": 0}

    if not os.path.isfile(abs_file_path):
        return {**base, "error": f"File not found: {abs_file_path}"}
    pairs = _parse_edit_markers(edit_instruction or "")
    if not pairs:
        return {**base, "error": ("edit_instruction must contain '<<<old<<< ... ===new=== ... >>>end>>>' "
                                  "markers. Nothing was changed.")}

    if run_tests is None:
        def run_tests(command):
            shell_cmd = command if os.name != "nt" else (
                f'"{os.environ.get("COMSPEC") or "cmd.exe"}" /d /s /c "{command}"')
            args = shell_cmd if os.name == "nt" else ["/bin/sh", "-c", command]
            return proc_tree.run(args, cwd=root, env=proc_tree.user_env({"PYTHONIOENCODING": "utf-8"}),
                                 timeout=timeout)

    def measure(content: str) -> dict:
        problem = _syntax_problem(abs_file_path, content)
        passed = failed = 0
        output = ""
        timed_out = False
        if test_command:
            try:
                res = run_tests(test_command)
                passed, failed = _eval_test_run(res)
                timed_out = bool(getattr(res, "timed_out", False))
                if timed_out:
                    failed = max(failed, 1)
                output = ((res.stdout or "") + ("\n" + res.stderr if res.stderr else "")).strip()
            except Exception as e:
                failed, output = 1, f"Could not run the tests: {e}"
        return {"syntax_error": problem, "tests_passed": passed, "tests_failed": failed,
                "timed_out": timed_out, "output": output}

    def score(m: dict) -> int:
        return m["tests_passed"] - m["tests_failed"] - (1000 if m["syntax_error"] else 0)

    with file_ops._file_lock(abs_file_path):
        try:
            info = file_ops._load(abs_file_path)
            with open(abs_file_path, "rb") as f:
                original_bytes = f.read()
        except OSError as e:
            return {**base, "error": f"Failed to read file: {e}"}
        original = info.text

        modified = original
        for i, (old, new) in enumerate(pairs, 1):
            count = modified.count(old) if old else 0
            if count != 1:
                why = "was not found" if count == 0 else f"matches {count} places (add more context)"
                return {**base, "error": f"Edit {i} {why}, so nothing was changed. Read the file and use its exact text."}
            modified = modified.replace(old, new, 1)
        if modified == original:
            return {**base, "error": "The edits do not change the file."}

        before = measure(original) if test_command else {"syntax_error": _syntax_problem(abs_file_path, original),
                                                         "tests_passed": 0, "tests_failed": 0, "timed_out": False,
                                                         "output": ""}
        try:
            file_ops._save(abs_file_path, info, modified)
        except Exception as e:
            return {**base, "error": f"Failed to write the edits: {e}"}
        after = measure(modified)

        kept = score(after) >= score(before)
        if not kept:
            try:
                file_ops._atomic_write(abs_file_path, original_bytes)
            except Exception as e:
                return {**base, "error": f"The edit made things worse and the original could not be put back: {e}"}

    final = after if kept else before
    fixed = kept and not after["syntax_error"] and after["tests_failed"] == 0 and (
        after["tests_passed"] > 0 or not test_command)
    if kept:
        message = "Kept the edit." + (" Tests pass." if fixed and test_command else "")
        if after["syntax_error"]:
            message += f" The file still has a syntax error: {after['syntax_error']}"
        elif test_command and after["tests_failed"]:
            message += " Some tests still fail; see test_output."
    else:
        message = ("Put the original file back, because the edit made things worse "
                   f"(tests passed {before['tests_passed']} → {after['tests_passed']}, "
                   f"failed {before['tests_failed']} → {after['tests_failed']}"
                   + (f", syntax error: {after['syntax_error']}" if after["syntax_error"] else "") + ").")
    out = after["output"]
    return {
        "fixed": fixed,
        "changed": kept,
        "kept": kept,
        "file": abs_file_path,
        "message": message,
        "tests_before": {"passed": before["tests_passed"], "failed": before["tests_failed"]},
        "tests_after": {"passed": after["tests_passed"], "failed": after["tests_failed"],
                        "timed_out": after["timed_out"]},
        "tests_passed": final["tests_passed"],
        "lint_errors": final["tests_failed"],
        "test_output": out[-4000:] if out else "",
        "iterations": 1,
    }
