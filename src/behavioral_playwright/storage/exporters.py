"""Exporters for JSON, NDJSON, CSV, SQLite, and Parquet."""

from __future__ import annotations

import csv
import json
import sqlite3
from typing import Any, Dict, Optional, Sequence

from behavioral_playwright.storage.base import BaseExporter


class JSONExporter(BaseExporter):
    def export(self, records: Sequence[Dict[str, Any]], target_path: str, **kwargs: Any) -> str:
        indent = kwargs.get("indent", 2)
        with open(target_path, "w", encoding="utf-8") as f:
            json.dump(list(records), f, indent=indent, default=str)
        return target_path


class NDJSONExporter(BaseExporter):
    def export(self, records: Sequence[Dict[str, Any]], target_path: str, **kwargs: Any) -> str:
        with open(target_path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, default=str) + "\n")
        return target_path


class CSVExporter(BaseExporter):
    def export(self, records: Sequence[Dict[str, Any]], target_path: str, **kwargs: Any) -> str:
        if not records:
            with open(target_path, "w", newline="", encoding="utf-8") as f:
                pass
            return target_path

        fieldnames = list(dict.fromkeys(k for rec in records for k in rec.keys()))
        with open(target_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for rec in records:
                # Ensure values are serializable
                row = {k: json.dumps(v, default=str) if isinstance(v, (dict, list)) else v for k, v in rec.items()}
                writer.writerow(row)
        return target_path


class SQLiteExporter(BaseExporter):
    def export(self, records: Sequence[Dict[str, Any]], target_path: str, **kwargs: Any) -> str:
        table_name = kwargs.get("table_name", "records")
        if not records:
            return target_path

        fields = list(dict.fromkeys(k for rec in records for k in rec.keys()))
        if not fields:
            return target_path

        safe_table = str(table_name).replace('"', '""')
        conn = sqlite3.connect(target_path, check_same_thread=False)
        try:
            cols = ", ".join(f'"{str(col).replace(chr(34), chr(34) * 2)}" TEXT' for col in fields)
            conn.execute(f'CREATE TABLE IF NOT EXISTS "{safe_table}" ({cols})')

            col_names = ", ".join(f'"{str(col).replace(chr(34), chr(34) * 2)}"' for col in fields)
            placeholders = ", ".join("?" for _ in fields)
            rows = []
            for rec in records:
                row_tuple = tuple(
                    json.dumps(rec.get(col), default=str) if isinstance(rec.get(col), (dict, list)) else str(rec.get(col, ""))
                    for col in fields
                )
                rows.append(row_tuple)

            conn.executemany(f'INSERT INTO "{safe_table}" ({col_names}) VALUES ({placeholders})', rows)
            conn.commit()
        finally:
            conn.close()
        return target_path


class DataStorageManager:
    """Unified manager for exporting and persisting records."""

    _EXPORTERS: Dict[str, BaseExporter] = {
        "json": JSONExporter(),
        "ndjson": NDJSONExporter(),
        "jsonl": NDJSONExporter(),
        "csv": CSVExporter(),
        "sqlite": SQLiteExporter(),
        "db": SQLiteExporter(),
    }

    def export(
        self,
        records: Sequence[Dict[str, Any]],
        target_path: str,
        format: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        if not target_path or not isinstance(target_path, str):
            raise ValueError("target_path must be a non-empty string path")
        fmt = (format or target_path.split(".")[-1]).lower()
        exporter = self._EXPORTERS.get(fmt)
        if not exporter:
            # Default to JSON
            exporter = self._EXPORTERS["json"]
        out = exporter.export(records, target_path, **kwargs)
        if not out or not isinstance(out, str):
            raise IOError(f"Storage export failed: exporter returned invalid path '{out}'")
        return out
