"""Потокобезопасный слой доступа к Microsoft Access (.accdb) через COM ADODB."""

from __future__ import annotations

import datetime
import decimal
import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import pythoncom
import win32com.client

_COM_LOCK = threading.RLock()
_RPC_E_CHANGED_MODE = -2147417850

# Константы ADODB DataTypeEnum / ParameterDirectionEnum / ObjectStateEnum
_AD_INTEGER = 3
_AD_DOUBLE = 5
_AD_CURRENCY = 6
_AD_DATE = 7
_AD_BOOLEAN = 11
_AD_VARIANT = 12
_AD_VAR_WCHAR = 202
_AD_LONG_VAR_WCHAR = 203
_AD_PARAM_INPUT = 1
_AD_STATE_OPEN = 1
_AD_OPEN_STATIC = 3
_AD_LOCK_READONLY = 1


class DbError(Exception):
    """Базовая ошибка слоя доступа к базе данных."""


class DbConstraintError(DbError):
    """Ошибка нарушения ограничений целостности, уникальности или обязательных полей."""


class DbValidationError(DbError):
    """Ошибка некорректного типа, формата или размера значения."""


def translate_com_error(exc: Exception) -> DbError:
    """Преобразует COM-исключение ACE OLEDB в понятную ошибку на русском языке."""
    desc = ""
    code = None
    excepinfo = getattr(exc, "excepinfo", None)
    if isinstance(excepinfo, tuple) and len(excepinfo) >= 3:
        desc = str(excepinfo[2] or "")
        if len(excepinfo) >= 6:
            code = excepinfo[5]
    if not desc:
        desc = str(exc)

    low = desc.lower()
    if (
        "related records" in low
        or "связанные записи" in low
        or code == -2147467259
        and "delete" in low
    ):
        return DbConstraintError(
            "Невозможно удалить или изменить запись: на неё ссылаются связанные записи в других таблицах."
        )
    if "related record is required" in low or "cannot add or change a record" in low:
        return DbConstraintError(
            "Ошибка внешнего ключа: указанная связанная запись не найдена в базе данных."
        )
    if "duplicate values" in low or "повторяющиеся значения" in low:
        return DbConstraintError(
            "Нарушение уникальности: запись с таким уникальным значением (например, номер крана, ИНН или телефон) уже существует."
        )
    if "cannot contain a null value" in low or "cannot be a zero-length string" in low:
        return DbConstraintError("Не заполнено обязательное поле.")
    if "data type mismatch" in low or "overflow" in low:
        return DbValidationError("Некорректный формат или допустимый диапазон значения поля.")
    if "too small to accept" in low or "text is too long" in low:
        return DbValidationError("Введённое значение превышает максимальную длину поля.")
    if "related" in low and "table" in low:
        return DbConstraintError(
            "Нарушение целостности связей между таблицами базы данных."
        )
    return DbError(f"Ошибка базы данных Access: {desc}")


def _normalize_param_value(val: Any) -> tuple[int, int, Any]:
    """Подбирает ADODB-тип и размер параметра для Python-значения."""
    if val is None:
        return _AD_VARIANT, -1, None
    if isinstance(val, bool):
        return _AD_BOOLEAN, -1, bool(val)
    if isinstance(val, int):
        return _AD_INTEGER, -1, int(val)
    if isinstance(val, float):
        return _AD_DOUBLE, -1, float(val)
    if isinstance(val, decimal.Decimal):
        return _AD_CURRENCY, -1, val
    if isinstance(val, datetime.datetime):
        # pywin32 трактует naive datetime как локальное время и сдвигает часовой пояс при передаче в VT_DATE.
        # Явная установка tzinfo=UTC сохраняет локальное настенное время в Access без сдвига.
        dt = val.replace(microsecond=0)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        dt = dt.replace(tzinfo=datetime.timezone.utc)
        return _AD_DATE, -1, dt
    if isinstance(val, datetime.date):
        dt = datetime.datetime(
            val.year, val.month, val.day, 0, 0, 0, tzinfo=datetime.timezone.utc
        )
        return _AD_DATE, -1, dt

    text = str(val)
    if len(text) > 255:
        return _AD_LONG_VAR_WCHAR, len(text), text
    return _AD_VAR_WCHAR, max(len(text), 1), text


def _normalize_field_value(val: Any) -> Any:
    """Нормализует значения, возвращаемые из ADODB.Recordset, в стандартные типы Python."""
    if isinstance(val, datetime.datetime):
        return datetime.datetime(
            val.year, val.month, val.day, val.hour, val.minute, val.second
        )
    return val


def _unwrap_execute_result(result: Any) -> Any:
    if isinstance(result, tuple):
        return result[0]
    return result


class DbSession:
    """Активная сессия работы с ADODB.Connection."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self._in_tx = False

    @property
    def in_transaction(self) -> bool:
        return self._in_tx

    def begin(self) -> None:
        if not self._in_tx:
            self._conn.BeginTrans()
            self._in_tx = True

    def commit(self) -> None:
        if self._in_tx:
            self._conn.CommitTrans()
            self._in_tx = False

    def rollback(self) -> None:
        if self._in_tx:
            try:
                self._conn.RollbackTrans()
            finally:
                self._in_tx = False

    def _build_command(self, sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> Any:
        cmd = win32com.client.Dispatch("ADODB.Command")
        cmd.ActiveConnection = self._conn
        cmd.CommandText = sql
        if params:
            for idx, val in enumerate(params):
                ad_type, size, normalized = _normalize_param_value(val)
                param = cmd.CreateParameter(
                    f"p{idx}", ad_type, _AD_PARAM_INPUT, size, normalized
                )
                cmd.Parameters.Append(param)
        return cmd

    def query_with_columns(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> tuple[list[str], list[dict[str, Any]]]:
        rs = None
        try:
            if params:
                cmd = self._build_command(sql, params)
                rs = _unwrap_execute_result(cmd.Execute())
            else:
                rs = win32com.client.Dispatch("ADODB.Recordset")
                rs.Open(sql, self._conn, _AD_OPEN_STATIC, _AD_LOCK_READONLY)

            field_count = rs.Fields.Count
            columns = [rs.Fields(i).Name for i in range(field_count)]
            rows: list[dict[str, Any]] = []
            while not rs.EOF:
                row = {
                    columns[i]: _normalize_field_value(rs.Fields(i).Value)
                    for i in range(field_count)
                }
                rows.append(row)
                rs.MoveNext()
            return columns, rows
        except pythoncom.com_error as exc:
            raise translate_com_error(exc) from exc
        finally:
            if rs is not None:
                try:
                    if rs.State == _AD_STATE_OPEN:
                        rs.Close()
                except Exception:
                    pass

    def query(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> list[dict[str, Any]]:
        _, rows = self.query_with_columns(sql, params)
        return rows

    def query_one(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def query_scalar(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> Any:
        row = self.query_one(sql, params)
        if not row:
            return None
        return next(iter(row.values()))

    def execute(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> int:
        try:
            if params:
                cmd = self._build_command(sql, params)
                res = cmd.Execute()
                if isinstance(res, tuple) and len(res) > 1 and isinstance(res[1], int):
                    return res[1]
                return 0
            res = self._conn.Execute(sql)
            if isinstance(res, tuple) and len(res) > 1 and isinstance(res[1], int):
                return res[1]
            return 0
        except pythoncom.com_error as exc:
            raise translate_com_error(exc) from exc

    def execute_insert(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> int:
        self.execute(sql, params)
        rs_id = None
        try:
            rs_id = _unwrap_execute_result(self._conn.Execute("SELECT @@IDENTITY"))
            val = rs_id.Fields(0).Value
            return int(val)
        except pythoncom.com_error as exc:
            raise translate_com_error(exc) from exc
        finally:
            if rs_id is not None:
                try:
                    if rs_id.State == _AD_STATE_OPEN:
                        rs_id.Close()
                except Exception:
                    pass


class AccessDb:
    """Потокобезопасная обёртка подключения к файлу Microsoft Access (.accdb)."""

    PROVIDERS = ("Microsoft.ACE.OLEDB.16.0", "Microsoft.ACE.OLEDB.12.0")

    def __init__(self, db_path: str) -> None:
        self.db_path = os.path.abspath(db_path)

    def _open_connection(self) -> Any:
        if not os.path.isfile(self.db_path):
            raise DbError(f"Файл базы данных не найден: {self.db_path}")

        last_exc: Exception | None = None
        for provider in self.PROVIDERS:
            conn = win32com.client.Dispatch("ADODB.Connection")
            conn_str = f"Provider={provider};Data Source={self.db_path};"
            try:
                conn.Open(conn_str)
                return conn
            except pythoncom.com_error as exc:
                last_exc = exc
                excepinfo = getattr(exc, "excepinfo", None)
                desc = str(excepinfo[2] if isinstance(excepinfo, tuple) and len(excepinfo) >= 3 else exc).lower()
                if "provider cannot be found" in desc or "не найден" in desc or "class not registered" in desc:
                    continue
                raise translate_com_error(exc) from exc
        raise DbError(
            f"Не удалось подключиться к базе данных Access ({self.db_path}): {last_exc}"
        )

    @contextmanager
    def connect(self) -> Iterator[DbSession]:
        """Открывает потокобезопасное COM-соединение с базой Access."""
        with _COM_LOCK:
            need_uninit = False
            try:
                pythoncom.CoInitialize()
                need_uninit = True
            except pythoncom.com_error as exc:
                if exc.hresult != _RPC_E_CHANGED_MODE:
                    raise
            conn = None
            session = None
            try:
                conn = self._open_connection()
                session = DbSession(conn)
                yield session
            finally:
                if session is not None and session.in_transaction:
                    try:
                        session.rollback()
                    except Exception:
                        pass
                if conn is not None:
                    try:
                        if conn.State == _AD_STATE_OPEN:
                            conn.Close()
                    except Exception:
                        pass
                conn = None
                session = None
                if need_uninit:
                    pythoncom.CoUninitialize()

    @contextmanager
    def transaction(self) -> Iterator[DbSession]:
        """Открывает соединение и транзакцию Access (Commit при успехе, Rollback при ошибке)."""
        with self.connect() as session:
            session.begin()
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    def query(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> list[dict[str, Any]]:
        with self.connect() as s:
            return s.query(sql, params)

    def query_with_columns(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> tuple[list[str], list[dict[str, Any]]]:
        with self.connect() as s:
            return s.query_with_columns(sql, params)

    def query_one(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> dict[str, Any] | None:
        with self.connect() as s:
            return s.query_one(sql, params)

    def query_scalar(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> Any:
        with self.connect() as s:
            return s.query_scalar(sql, params)

    def execute(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> int:
        with self.connect() as s:
            return s.execute(sql, params)

    def execute_insert(
        self, sql: str, params: tuple[Any, ...] | list[Any] | None = None
    ) -> int:
        with self.connect() as s:
            return s.execute_insert(sql, params)
