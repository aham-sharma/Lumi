"""
jarvis/plugins/security_tools.py - File hashing, AES encryption, and local password vault.

Tools: file_hash, encrypt_file, decrypt_file, vault_store, vault_get, vault_list, vault_delete
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.security_tools")

_VAULT_PATH = Path.home() / ".jarvis" / "vault.enc"


class SecurityToolsPlugin(Plugin):
    name = "security_tools"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "file_hash",
                "description": (
                    "Calculate cryptographic hash(es) of a file. "
                    "Use to verify download integrity or detect tampering."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "algorithm": {
                            "type": "string",
                            "enum": ["md5", "sha1", "sha256", "sha512", "all"],
                            "default": "all",
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "encrypt_file",
                "description": (
                    "Encrypt a file with a password (AES-256 via Fernet). "
                    "Creates a .enc file. IMPORTANT: if you forget the password the file cannot be recovered."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "password": {"type": "string"},
                        "delete_original": {
                            "type": "boolean",
                            "description": "Delete original after encrypting (default: false)",
                            "default": False,
                        },
                    },
                    "required": ["path", "password"],
                },
            },
            {
                "name": "decrypt_file",
                "description": "Decrypt a file previously encrypted by encrypt_file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the .enc file"},
                        "password": {"type": "string"},
                        "output_path": {
                            "type": "string",
                            "description": "Where to save decrypted file (default: same dir, .enc removed)",
                        },
                    },
                    "required": ["path", "password"],
                },
            },
            {
                "name": "vault_store",
                "description": "Store a password or secret in the local encrypted vault.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "master_password": {"type": "string"},
                        "key": {"type": "string", "description": "Label, e.g. 'gmail' or 'netflix'"},
                        "value": {"type": "string", "description": "The secret to store"},
                    },
                    "required": ["master_password", "key", "value"],
                },
            },
            {
                "name": "vault_get",
                "description": "Retrieve a secret from the encrypted vault.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "master_password": {"type": "string"},
                        "key": {"type": "string"},
                    },
                    "required": ["master_password", "key"],
                },
            },
            {
                "name": "vault_list",
                "description": "List all entry names in the vault (values are never shown in list).",
                "input_schema": {
                    "type": "object",
                    "properties": {"master_password": {"type": "string"}},
                    "required": ["master_password"],
                },
            },
            {
                "name": "vault_delete",
                "description": "Delete an entry from the vault.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "master_password": {"type": "string"},
                        "key": {"type": "string"},
                    },
                    "required": ["master_password", "key"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "file_hash":
                return self._file_hash(args["path"], args.get("algorithm", "all"))
            case "encrypt_file":
                return self._encrypt_file(args)
            case "decrypt_file":
                return self._decrypt_file(args)
            case "vault_store":
                return self._vault("store", args)
            case "vault_get":
                return self._vault("get", args)
            case "vault_list":
                return self._vault("list", args)
            case "vault_delete":
                return self._vault("delete", args)
        return f"Unknown security_tools tool: {tool_name}"

    # ── Hashing ───────────────────────────────────────────────────────────────

    def _file_hash(self, path: str, algorithm: str) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"
        try:
            data = p.read_bytes()
            algos = ["md5", "sha1", "sha256", "sha512"] if algorithm == "all" else [algorithm]
            lines = [f"Hashes for {p.name}:"]
            for algo in algos:
                lines.append(f"  {algo.upper()}: {hashlib.new(algo, data).hexdigest()}")
            return "\n".join(lines)
        except Exception as e:
            return f"Hash error: {e}"

    # ── Cipher factory ────────────────────────────────────────────────────────

    def _make_cipher(self, password: str, salt: bytes):
        try:
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.backends import default_backend
            from cryptography.fernet import Fernet
            import base64
        except ImportError:
            return None, "cryptography not installed. Run: pip install cryptography"

        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32, salt=salt,
            iterations=480_000, backend=default_backend(),
        )
        key = base64.urlsafe_b64encode(kdf.derive(password.encode()))
        return Fernet(key), None

    # ── File encryption ───────────────────────────────────────────────────────

    def _encrypt_file(self, args: dict) -> str:
        p = Path(args["path"]).expanduser()
        if not p.exists():
            return f"File not found: {args['path']}"
        salt = os.urandom(16)
        cipher, err = self._make_cipher(args["password"], salt)
        if err:
            return err
        try:
            encrypted = cipher.encrypt(p.read_bytes())
            out = p.with_suffix(p.suffix + ".enc")
            out.write_bytes(salt + encrypted)
            if args.get("delete_original", False):
                p.unlink()
                return f"Encrypted (original deleted): {out}"
            return f"Encrypted: {out}\nOriginal kept: {p}"
        except Exception as e:
            return f"Encryption failed: {e}"

    def _decrypt_file(self, args: dict) -> str:
        p = Path(args["path"]).expanduser()
        if not p.exists():
            return f"File not found: {args['path']}"
        out_arg = args.get("output_path", "")
        if out_arg:
            out = Path(out_arg).expanduser()
        else:
            name = p.name[:-4] if p.name.endswith(".enc") else p.name + ".dec"
            out = p.parent / name
        try:
            raw = p.read_bytes()
            salt, encrypted = raw[:16], raw[16:]
            cipher, err = self._make_cipher(args["password"], salt)
            if err:
                return err
            from cryptography.fernet import InvalidToken
            try:
                data = cipher.decrypt(encrypted)
            except InvalidToken:
                return "Decryption failed: wrong password or corrupted file."
            out.write_bytes(data)
            return f"Decrypted: {out}"
        except Exception as e:
            return f"Decryption failed: {e}"

    # ── Vault ─────────────────────────────────────────────────────────────────

    def _load_vault(self, master: str) -> tuple[dict | None, str | None]:
        _VAULT_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not _VAULT_PATH.exists():
            salt = os.urandom(16)
            cipher, err = self._make_cipher(master, salt)
            if err:
                return None, err
            _VAULT_PATH.write_bytes(salt + cipher.encrypt(b"{}"))
            return {}, None
        raw = _VAULT_PATH.read_bytes()
        salt, encrypted = raw[:16], raw[16:]
        cipher, err = self._make_cipher(master, salt)
        if err:
            return None, err
        try:
            from cryptography.fernet import InvalidToken
            return json.loads(cipher.decrypt(encrypted)), None
        except Exception:
            return None, "Wrong master password or vault is corrupted."

    def _save_vault(self, vault_data: dict, master: str) -> str | None:
        raw = _VAULT_PATH.read_bytes()
        salt = raw[:16]
        cipher, err = self._make_cipher(master, salt)
        if err:
            return err
        _VAULT_PATH.write_bytes(salt + cipher.encrypt(json.dumps(vault_data).encode()))
        return None

    def _vault(self, op: str, args: dict) -> str:
        master = args["master_password"]
        vault, err = self._load_vault(master)
        if err:
            return err

        if op == "list":
            return ("Vault entries:\n" + "\n".join(f"  • {k}" for k in sorted(vault))) if vault else "Vault is empty."

        if op == "get":
            key = args["key"]
            return f"{key}: {vault[key]}" if key in vault else f"No entry named '{key}'."

        if op == "store":
            vault[args["key"]] = args["value"]
            return self._save_vault(vault, master) or f"Stored '{args['key']}' in vault."

        if op == "delete":
            key = args["key"]
            if key not in vault:
                return f"No entry named '{key}'."
            del vault[key]
            return self._save_vault(vault, master) or f"Deleted '{key}' from vault."

        return "Unknown vault operation."
