"""Opt-in, fail-closed ML2 policy inference for the clean hybrid runtime.

Importing this module has no behavioral effect.  A caller must explicitly load a
content-addressed deployment sidecar and call :meth:`ML2PolicyRuntime.select`.
The live adapter remains the sole authority for public-state canonicalization,
candidate compilation, action hashes, and conversion to the hybrid action type.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import copy
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import hmac
from importlib import import_module
import importlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import struct
import sys
import threading
import time
from types import ModuleType
from typing import Any


ML2_DEPLOYMENT_SCHEMA_VERSION = "hybrid_clean.ml2_deployment.v1"
ML2_RUNTIME_DIR = "ml2_runtime"
ML2_ARTIFACT_PATH = "ml2_runtime/model.rustnet.json"
ML2_LIBRARY_PATH = "ml2_runtime/libmlterm_rustnet_v2.so"
ML2_CATALOG_PATH = "ml2_runtime/candidate_catalog.json"
ML2_MAX_CANDIDATES = 64
ML2_BASE_WIDTH = 12

_BOARD_SIZE = 28
_STATE_PLANES = 40
_STATE_SCALARS = 38
_ACTION_PLANES = 8
_ACTION_SCALARS = 8
_SIDECAR_MAX_BYTES = 4 * 1024 * 1024
_ASSET_MAX_BYTES = 2 * 1024 * 1024 * 1024
_ARCHIVE_MAX_BYTES = 50_000_000
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_SIDECAR_RE = re.compile(r"deployment\.([0-9a-f]{64})\.json\Z")
_GLIBC_RE = re.compile(r"[0-9]+(?:\.[0-9]+)+\Z")
_REQUIRED_SYMBOLS = (
    "mlterm_rustnet_create",
    "mlterm_rustnet_pointer_value_forward",
    "mlterm_rustnet_destroy",
)
_REQUIRED_SOURCE_PATHS = frozenset(
    (
        "tools/__init__.py",
        "tools/ml/__init__.py",
        "tools/ml/schema.py",
        "tools/ml2/__init__.py",
        "tools/ml2/data/__init__.py",
        "tools/ml2/data/candidate_compiler.py",
        "tools/ml2/data/contract.py",
        "tools/ml2/data/util.py",
        "tools/ml2/modeling/__init__.py",
        "tools/ml2/modeling/abi.py",
        "tools/ml2/rustnet/__init__.py",
        "tools/ml2/rustnet/ctypes_wrapper.py",
        "core/candidates/__init__.py",
        "core/candidates/compiler.py",
        "core/candidates/mechanics.py",
        "core/candidates/model.py",
        "core/game/__init__.py",
        "core/game/adapters.py",
        "core/game/arena.py",
        "core/game/canonical.py",
        "core/game/constants.py",
        "core/game/mechanics.py",
        "core/game/model.py",
        "core/game/policy.py",
        "runtime/live_adapter.py",
        "runtime/ml2_live_adapter.py",
    )
)
_IMPORT_PREFIXES = (
    "tools",
    "core",
    "runtime",
    "algos",
)
_IMPORT_LOCK = threading.RLock()


class ML2PolicyRuntimeError(RuntimeError):
    """The opt-in policy runtime could not produce a verified decision."""


class ML2DeploymentError(ML2PolicyRuntimeError):
    """The deployment sidecar or one of its checksum-pinned assets is invalid."""


class ML2PolicyDeadlineExceeded(ML2PolicyRuntimeError):
    """The caller's monotonic inference deadline has expired."""

    _terminal_deadline = True


@dataclass(frozen=True, slots=True)
class ML2Deployment:
    """Verified paths and identities from one deployment sidecar."""

    package_root: Path
    sidecar_path: Path
    sidecar_sha256: str
    artifact_path: Path
    artifact_sha256: str
    library_path: Path
    library_sha256: str
    catalog_path: Path
    catalog_file_sha256: str
    catalog_content_sha256: str
    compiler_source_sha256: str
    candidate_order: str


@dataclass(frozen=True, slots=True)
class _VerifiedModules:
    adapter: Any
    compiler: Any
    contract: Any
    wrapper_class: Any
    module_graph: Mapping[str, ModuleType]


@dataclass(frozen=True, slots=True)
class ML2PolicyTiming:
    """Monotonic elapsed times for observability, never policy identity."""

    compile_seconds: float
    inference_seconds: float
    total_seconds: float


@dataclass(frozen=True, slots=True)
class ML2PolicyDecision:
    """Immutable model output and both action representations.

    Timing is excluded from equality so repeated identical calls compare by
    policy content rather than scheduler noise.
    """

    ml2_action: Any
    hybrid_action: Any
    selected_index: int
    action_hash: str
    candidate_hashes: tuple[str, ...]
    order_sha256: str
    state_context_sha256: str
    catalog_sha256: str
    sidecar_sha256: str
    artifact_sha256: str
    library_sha256: str
    value: float
    wdl_logits: tuple[float, float, float]
    wdl_probabilities: tuple[float, float, float]
    pointer_logits: tuple[float, ...]
    pointer_probabilities: tuple[float, ...]
    timing: ML2PolicyTiming = field(compare=False)


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_json_bytes(value: Any, *, newline: bool) -> bytes:
    try:
        text = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ML2DeploymentError(f"deployment JSON is not canonicalizable: {exc}") from exc
    return (text + ("\n" if newline else "")).encode("utf-8")


def _sha256_json(value: Any) -> str:
    return _sha256_bytes(_canonical_json_bytes(value, newline=False))


def _strict_json(raw: bytes, label: str) -> Mapping[str, Any]:
    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key {key!r}")
            result[key] = value
        return result

    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=object_pairs)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ML2DeploymentError(f"{label} is not strict UTF-8 JSON: {exc}") from exc
    if not isinstance(parsed, Mapping):
        raise ML2DeploymentError(f"{label} root must be an object")
    return parsed


def _exact_mapping(value: Any, keys: set[str], label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise ML2DeploymentError(f"{label} must contain exactly {sorted(keys)}")
    return value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise ML2DeploymentError(f"{label} must be a lowercase SHA-256")
    return value


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ML2DeploymentError(f"{label} must be a non-empty string")
    return value


def _strict_int(value: Any, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ML2DeploymentError(f"{label} must be an integer >= {minimum}")
    return value


def _glibc_version(value: Any, label: str) -> tuple[int, ...]:
    if not isinstance(value, str) or _GLIBC_RE.fullmatch(value) is None:
        raise ML2DeploymentError(f"{label} must be a dotted numeric version")
    return tuple(int(piece) for piece in value.split("."))


_ELF64_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
_ELF64_PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")
_ELF64_SECTION_HEADER = struct.Struct("<IIQQQQIIQQ")
_ELF64_DYNAMIC = struct.Struct("<qQ")
_ELF64_SYMBOL = struct.Struct("<IBBHQQ")
_ELF64_VERNEED = struct.Struct("<HHIII")
_ELF64_VERNAUX = struct.Struct("<IHHII")
_ELF_U64_MAX = (1 << 64) - 1
_ELF_GLIBC_RE = re.compile(rb"GLIBC_([0-9]+(?:\.[0-9]+)+)\Z")


@dataclass(frozen=True, slots=True)
class _ElfProgram:
    kind: int
    flags: int
    offset: int
    address: int
    file_size: int
    memory_size: int
    alignment: int


@dataclass(frozen=True, slots=True)
class _ElfSection:
    name_offset: int
    kind: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    alignment: int
    entry_size: int


def _elf_region(raw: bytes, offset: int, size: int, label: str) -> tuple[int, int]:
    if offset > _ELF_U64_MAX - size:
        raise ML2DeploymentError(f"RustNet ELF {label} range overflows ELF64")
    end = offset + size
    if offset > len(raw) or end > len(raw):
        raise ML2DeploymentError(f"RustNet ELF {label} range is truncated")
    return offset, end


def _elf_table_region(
    raw: bytes,
    offset: int,
    count: int,
    entry_size: int,
    label: str,
) -> tuple[int, int]:
    if entry_size < 1 or count > _ELF_U64_MAX // entry_size:
        raise ML2DeploymentError(f"RustNet ELF {label} table size overflows ELF64")
    return _elf_region(raw, offset, count * entry_size, f"{label} table")


def _elf_u64_end(start: int, size: int, label: str) -> int:
    if start > _ELF_U64_MAX - size:
        raise ML2DeploymentError(f"RustNet ELF {label} range overflows ELF64")
    return start + size


def _elf_no_overlaps(
    regions: Sequence[tuple[str, tuple[int, int]]],
    label: str,
) -> None:
    nonempty = sorted(
        (start, end, name)
        for name, (start, end) in regions
        if start != end
    )
    for (_, previous_end, previous_name), (start, _, name) in zip(
        nonempty, nonempty[1:]
    ):
        if start < previous_end:
            raise ML2DeploymentError(
                f"RustNet ELF {label} overlap: {previous_name} and {name}"
            )


def _elf_power_of_two(value: int) -> bool:
    return value > 0 and value & (value - 1) == 0


def _elf_c_string(table: bytes, offset: int, label: str) -> bytes:
    if offset >= len(table):
        raise ML2DeploymentError(f"RustNet ELF {label} string offset is out of range")
    end = table.find(b"\0", offset)
    if end < 0:
        raise ML2DeploymentError(f"RustNet ELF {label} string is unterminated")
    return table[offset:end]


def _elf_single_section(
    sections: Sequence[_ElfSection], kind: int, label: str
) -> tuple[int, _ElfSection]:
    matches = [(index, section) for index, section in enumerate(sections) if section.kind == kind]
    if len(matches) != 1:
        raise ML2DeploymentError(f"RustNet ELF must contain exactly one {label} section")
    return matches[0]


def _elf_single_dynamic_value(
    values: Mapping[int, list[int]], tag: int, label: str
) -> int:
    matches = values.get(tag, ())
    if len(matches) != 1:
        raise ML2DeploymentError(f"RustNet ELF dynamic table must contain one {label}")
    return matches[0]


def _elf_in_load(section: _ElfSection, load: _ElfProgram) -> bool:
    address_end = _elf_u64_end(section.address, section.size, "section address")
    load_address_end = _elf_u64_end(load.address, load.memory_size, "load address")
    if section.address < load.address or address_end > load_address_end:
        return False
    if section.kind == 8:  # SHT_NOBITS has no file-backed bytes.
        return True
    file_end = section.offset + section.size
    load_file_end = load.offset + load.file_size
    return (
        load.offset <= section.offset
        and file_end <= load_file_end
        and section.address - load.address == section.offset - load.offset
    )


def _elf_version_needs(
    raw: bytes,
    section: _ElfSection,
    dynamic_strings: bytes,
    expected_count: int,
) -> Mapping[int, bytes]:
    data = raw[section.offset : section.offset + section.size]
    if (
        expected_count < 1
        or section.info != expected_count
        or expected_count > len(data) // (_ELF64_VERNEED.size + _ELF64_VERNAUX.size)
    ):
        raise ML2DeploymentError("RustNet ELF version-need count is inconsistent")
    result: dict[int, bytes] = {}
    occupied: list[tuple[str, tuple[int, int]]] = []
    record_offset = 0
    for record_index in range(expected_count):
        record_region = _elf_region(
            data, record_offset, _ELF64_VERNEED.size, f"version need {record_index}"
        )
        occupied.append((f"version need {record_index}", record_region))
        version, auxiliary_count, file_name, auxiliary_delta, next_delta = (
            _ELF64_VERNEED.unpack_from(data, record_offset)
        )
        if (
            version != 1
            or auxiliary_count < 1
            or auxiliary_count > len(data) // _ELF64_VERNAUX.size
        ):
            raise ML2DeploymentError("RustNet ELF version-need record is malformed")
        if not _elf_c_string(dynamic_strings, file_name, "version provider"):
            raise ML2DeploymentError("RustNet ELF version provider is empty")
        if auxiliary_delta < _ELF64_VERNEED.size or auxiliary_delta % 4:
            raise ML2DeploymentError("RustNet ELF version-need auxiliary offset is malformed")
        auxiliary_offset = record_offset + auxiliary_delta
        for auxiliary_index in range(auxiliary_count):
            auxiliary_region = _elf_region(
                data,
                auxiliary_offset,
                _ELF64_VERNAUX.size,
                f"version auxiliary {record_index}:{auxiliary_index}",
            )
            occupied.append(
                (f"version auxiliary {record_index}:{auxiliary_index}", auxiliary_region)
            )
            _, _, raw_index, name_offset, auxiliary_next = _ELF64_VERNAUX.unpack_from(
                data, auxiliary_offset
            )
            version_index = raw_index & 0x7FFF
            version_name = _elf_c_string(dynamic_strings, name_offset, "symbol version")
            if version_index <= 1 or not version_name or version_index in result:
                raise ML2DeploymentError("RustNet ELF version auxiliary is malformed")
            result[version_index] = version_name
            last_auxiliary = auxiliary_index + 1 == auxiliary_count
            if last_auxiliary:
                if auxiliary_next != 0:
                    raise ML2DeploymentError(
                        "RustNet ELF final version auxiliary has a next offset"
                    )
            else:
                if auxiliary_next < _ELF64_VERNAUX.size or auxiliary_next % 4:
                    raise ML2DeploymentError(
                        "RustNet ELF version auxiliary next offset is malformed"
                    )
                auxiliary_offset += auxiliary_next
        last_record = record_index + 1 == expected_count
        if last_record:
            if next_delta != 0:
                raise ML2DeploymentError("RustNet ELF final version need has a next offset")
        else:
            if next_delta < _ELF64_VERNEED.size or next_delta % 4:
                raise ML2DeploymentError("RustNet ELF version-need next offset is malformed")
            record_offset += next_delta
    _elf_no_overlaps(occupied, "version metadata")
    return result


def _verify_linux_library(path: Path, maximum_glibc: str, allowed_glibc: str) -> None:
    maximum = _glibc_version(maximum_glibc, "library.maximum_glibc")
    allowed = _glibc_version(allowed_glibc, "library.allowed_maximum_glibc")
    if maximum > allowed:
        raise ML2DeploymentError("library maximum_glibc exceeds allowed_maximum_glibc")
    raw = _read_bounded(path, _ASSET_MAX_BYTES, "Linux RustNet library")
    if len(raw) < _ELF64_HEADER.size or raw[:6] != b"\x7fELF\x02\x01":
        raise ML2DeploymentError("RustNet library is not little-endian ELF64")
    (
        identity,
        elf_type,
        machine,
        version,
        _,
        program_offset,
        section_offset,
        flags,
        header_size,
        program_entry_size,
        program_count,
        section_entry_size,
        section_count,
        string_section_index,
    ) = _ELF64_HEADER.unpack_from(raw)
    if identity[6] != 1 or identity[8] != 0 or any(identity[9:]):
        raise ML2DeploymentError("RustNet ELF identification is malformed")
    if elf_type != 3:
        raise ML2DeploymentError("RustNet library ELF type is not ET_DYN")
    if machine != 62:
        raise ML2DeploymentError("RustNet library ELF machine is not x86_64")
    if version != 1 or flags != 0 or header_size != _ELF64_HEADER.size:
        raise ML2DeploymentError("RustNet ELF header metadata is malformed")
    if (
        program_count in (0, 0xFFFF)
        or program_entry_size != _ELF64_PROGRAM_HEADER.size
        or section_count == 0
        or section_count >= 0xFF00
        or section_entry_size != _ELF64_SECTION_HEADER.size
        or string_section_index in (0, 0xFFFF)
        or string_section_index >= section_count
        or string_section_index >= 0xFF00
        or program_offset % 8
        or section_offset % 8
    ):
        raise ML2DeploymentError("RustNet ELF table metadata is malformed")

    program_table = _elf_table_region(
        raw,
        program_offset,
        program_count,
        program_entry_size,
        "program header",
    )
    section_table = _elf_table_region(
        raw,
        section_offset,
        section_count,
        section_entry_size,
        "section header",
    )
    control_regions = (
        ("ELF header", (0, header_size)),
        ("program header table", program_table),
        ("section header table", section_table),
    )
    _elf_no_overlaps(control_regions, "control-region")

    programs: list[_ElfProgram] = []
    for index in range(program_count):
        values = _ELF64_PROGRAM_HEADER.unpack_from(
            raw, program_offset + index * program_entry_size
        )
        kind, program_flags, offset, address, _, file_size, memory_size, alignment = values
        if alignment not in (0, 1) and not _elf_power_of_two(alignment):
            raise ML2DeploymentError(f"RustNet ELF program {index} alignment is invalid")
        _elf_region(raw, offset, file_size, f"program {index}")
        _elf_u64_end(address, memory_size, f"program {index} address")
        if kind == 1:  # PT_LOAD
            if file_size > memory_size:
                raise ML2DeploymentError(f"RustNet ELF load program {index} shrinks in memory")
            if alignment > 1 and address % alignment != offset % alignment:
                raise ML2DeploymentError(
                    f"RustNet ELF load program {index} has incongruent alignment"
                )
        programs.append(
            _ElfProgram(
                kind,
                program_flags,
                offset,
                address,
                file_size,
                memory_size,
                alignment,
            )
        )
    loads = [program for program in programs if program.kind == 1]
    if not loads or not any(
        load.offset == 0 and load.file_size >= program_table[1] for load in loads
    ):
        raise ML2DeploymentError("RustNet ELF headers are not covered by a load segment")
    _elf_no_overlaps(
        [
            (f"load program {index}", (load.offset, load.offset + load.file_size))
            for index, load in enumerate(loads)
        ],
        "load-segment file",
    )
    _elf_no_overlaps(
        [
            (
                f"load program {index}",
                (
                    load.address,
                    _elf_u64_end(load.address, load.memory_size, f"load program {index}"),
                ),
            )
            for index, load in enumerate(loads)
        ],
        "load-segment memory",
    )
    dynamic_programs = [program for program in programs if program.kind == 2]
    if len(dynamic_programs) != 1:
        raise ML2DeploymentError("RustNet ELF must contain exactly one PT_DYNAMIC segment")

    sections: list[_ElfSection] = []
    section_regions: list[tuple[str, tuple[int, int]]] = []
    for index in range(section_count):
        section = _ElfSection(
            *_ELF64_SECTION_HEADER.unpack_from(
                raw, section_offset + index * section_entry_size
            )
        )
        if section.alignment not in (0, 1) and not _elf_power_of_two(section.alignment):
            raise ML2DeploymentError(f"RustNet ELF section {index} alignment is invalid")
        if section.entry_size and section.size % section.entry_size:
            raise ML2DeploymentError(f"RustNet ELF section {index} entry size is invalid")
        _elf_u64_end(section.address, section.size, f"section {index} address")
        if section.kind == 8:  # SHT_NOBITS
            if section.offset > len(raw):
                raise ML2DeploymentError(f"RustNet ELF section {index} offset is truncated")
        else:
            region = _elf_region(raw, section.offset, section.size, f"section {index}")
            if section.size:
                section_regions.append((f"section {index}", region))
        if section.alignment > 1:
            if section.kind != 8 and section.offset % section.alignment:
                raise ML2DeploymentError(f"RustNet ELF section {index} offset is misaligned")
            if section.flags & 2 and section.address % section.alignment:
                raise ML2DeploymentError(f"RustNet ELF section {index} address is misaligned")
        sections.append(section)
    if sections[0] != _ElfSection(0, 0, 0, 0, 0, 0, 0, 0, 0, 0) or any(
        section.kind == 0 for section in sections[1:]
    ):
        raise ML2DeploymentError("RustNet ELF null section is malformed")
    _elf_no_overlaps([*control_regions, *section_regions], "section/control-region")

    string_section = sections[string_section_index]
    if string_section.kind != 3 or string_section.size < 2:
        raise ML2DeploymentError("RustNet ELF section-name string table is malformed")
    section_names_raw = raw[
        string_section.offset : string_section.offset + string_section.size
    ]
    if section_names_raw[0] != 0 or section_names_raw[-1] != 0:
        raise ML2DeploymentError("RustNet ELF section-name string table is malformed")
    section_names: list[str] = []
    for index, section in enumerate(sections):
        try:
            name = _elf_c_string(
                section_names_raw, section.name_offset, f"section {index} name"
            ).decode("ascii")
        except UnicodeDecodeError as exc:
            raise ML2DeploymentError("RustNet ELF section name is not ASCII") from exc
        if index and not name:
            raise ML2DeploymentError(f"RustNet ELF section {index} has no name")
        section_names.append(name)
    for index, section in enumerate(sections[1:], start=1):
        if section.flags & 2 and not any(_elf_in_load(section, load) for load in loads):
            raise ML2DeploymentError(
                f"RustNet ELF allocated section {section_names[index]!r} is outside PT_LOAD"
            )

    dynamic_index, dynamic_section = _elf_single_section(sections, 6, "SHT_DYNAMIC")
    dynamic_symbol_index, dynamic_symbol_section = _elf_single_section(
        sections, 11, "SHT_DYNSYM"
    )
    version_symbol_index, version_symbol_section = _elf_single_section(
        sections, 0x6FFFFFFF, "SHT_GNU_versym"
    )
    version_need_index, version_need_section = _elf_single_section(
        sections, 0x6FFFFFFE, "SHT_GNU_verneed"
    )
    del dynamic_index, version_symbol_index, version_need_index
    if (
        dynamic_section.entry_size != _ELF64_DYNAMIC.size
        or dynamic_symbol_section.entry_size != _ELF64_SYMBOL.size
        or version_symbol_section.entry_size != 2
        or dynamic_section.link >= section_count
        or dynamic_symbol_section.link >= section_count
        or version_symbol_section.link != dynamic_symbol_index
        or version_need_section.link >= section_count
    ):
        raise ML2DeploymentError("RustNet ELF dynamic section links are malformed")
    dynamic_string_index = dynamic_symbol_section.link
    if (
        dynamic_section.link != dynamic_string_index
        or version_need_section.link != dynamic_string_index
        or sections[dynamic_string_index].kind != 3
    ):
        raise ML2DeploymentError("RustNet ELF dynamic string-table links differ")
    dynamic_string_section = sections[dynamic_string_index]
    dynamic_strings = raw[
        dynamic_string_section.offset : dynamic_string_section.offset
        + dynamic_string_section.size
    ]
    if len(dynamic_strings) < 2 or dynamic_strings[0] != 0 or dynamic_strings[-1] != 0:
        raise ML2DeploymentError("RustNet ELF dynamic string table is malformed")

    dynamic_program = dynamic_programs[0]
    if (
        dynamic_program.offset != dynamic_section.offset
        or dynamic_program.address != dynamic_section.address
        or dynamic_program.file_size != dynamic_section.size
        or dynamic_program.memory_size != dynamic_section.size
    ):
        raise ML2DeploymentError("RustNet ELF PT_DYNAMIC differs from SHT_DYNAMIC")
    dynamic_values: dict[int, list[int]] = {}
    saw_dynamic_null = False
    for offset in range(
        dynamic_section.offset,
        dynamic_section.offset + dynamic_section.size,
        _ELF64_DYNAMIC.size,
    ):
        tag, value = _ELF64_DYNAMIC.unpack_from(raw, offset)
        if saw_dynamic_null:
            if tag != 0 or value != 0:
                raise ML2DeploymentError("RustNet ELF dynamic table has data after DT_NULL")
            continue
        if tag == 0:
            if value != 0:
                raise ML2DeploymentError("RustNet ELF DT_NULL entry is malformed")
            saw_dynamic_null = True
            continue
        if tag < 0:
            raise ML2DeploymentError("RustNet ELF dynamic tag is malformed")
        dynamic_values.setdefault(tag, []).append(value)
    if not saw_dynamic_null:
        raise ML2DeploymentError("RustNet ELF dynamic table has no DT_NULL")

    if (
        _elf_single_dynamic_value(dynamic_values, 5, "DT_STRTAB")
        != dynamic_string_section.address
        or _elf_single_dynamic_value(dynamic_values, 6, "DT_SYMTAB")
        != dynamic_symbol_section.address
        or _elf_single_dynamic_value(dynamic_values, 10, "DT_STRSZ")
        != dynamic_string_section.size
        or _elf_single_dynamic_value(dynamic_values, 11, "DT_SYMENT")
        != _ELF64_SYMBOL.size
        or _elf_single_dynamic_value(dynamic_values, 0x6FFFFFF0, "DT_VERSYM")
        != version_symbol_section.address
        or _elf_single_dynamic_value(dynamic_values, 0x6FFFFFFE, "DT_VERNEED")
        != version_need_section.address
    ):
        raise ML2DeploymentError("RustNet ELF dynamic pointers differ from sections")
    version_need_count = _elf_single_dynamic_value(
        dynamic_values, 0x6FFFFFFF, "DT_VERNEEDNUM"
    )
    version_needs = _elf_version_needs(
        raw, version_need_section, dynamic_strings, version_need_count
    )

    symbol_count = dynamic_symbol_section.size // _ELF64_SYMBOL.size
    if symbol_count < len(_REQUIRED_SYMBOLS) + 2 or dynamic_symbol_section.info != 1:
        raise ML2DeploymentError("RustNet ELF dynamic symbol table metadata is malformed")
    if version_symbol_section.size != symbol_count * 2:
        raise ML2DeploymentError("RustNet ELF version-symbol table size differs from DYNSYM")
    version_indices = struct.unpack_from(
        f"<{symbol_count}H", raw, version_symbol_section.offset
    )
    first_symbol = _ELF64_SYMBOL.unpack_from(raw, dynamic_symbol_section.offset)
    if any(first_symbol) or version_indices[0] != 0:
        raise ML2DeploymentError("RustNet ELF null dynamic symbol is malformed")

    required = {name.encode("ascii"): 0 for name in _REQUIRED_SYMBOLS}
    glibc_versions: set[str] = set()
    for index in range(1, symbol_count):
        symbol = _ELF64_SYMBOL.unpack_from(
            raw, dynamic_symbol_section.offset + index * _ELF64_SYMBOL.size
        )
        name_offset, info, other, section_index, value, size = symbol
        name = _elf_c_string(dynamic_strings, name_offset, f"dynamic symbol {index}")
        binding, symbol_type = info >> 4, info & 0xF
        visibility = other & 0x3
        if other & ~0x3:
            raise ML2DeploymentError(f"RustNet ELF dynamic symbol {index} flags are malformed")
        if section_index >= section_count and section_index not in (0xFFF1, 0xFFF2):
            raise ML2DeploymentError(
                f"RustNet ELF dynamic symbol {index} section index is invalid"
            )
        if name in required:
            if (
                binding not in (1, 2)
                or symbol_type != 2
                or visibility not in (0, 3)
                or not 0 < section_index < section_count
                or not size
            ):
                raise ML2DeploymentError(
                    f"RustNet ELF required symbol {name.decode('ascii')} is not exported"
                )
            target = sections[section_index]
            if (
                target.kind == 8
                or target.flags & 6 != 6
                or value < target.address
                or size > target.address + target.size - value
            ):
                raise ML2DeploymentError(
                    f"RustNet ELF required symbol {name.decode('ascii')} is not a defined function"
                )
            required[name] += 1
        version_index = version_indices[index] & 0x7FFF
        if section_index == 0 and version_index > 1:
            version_name = version_needs.get(version_index)
            if version_name is None:
                raise ML2DeploymentError(
                    f"RustNet ELF symbol {index} has an unknown required version"
                )
            match = _ELF_GLIBC_RE.fullmatch(version_name)
            if match is not None:
                glibc_versions.add(match.group(1).decode("ascii"))
    invalid_required = [
        name.decode("ascii") for name, count in required.items() if count != 1
    ]
    if invalid_required:
        raise ML2DeploymentError(
            f"RustNet ELF required exports are missing or duplicated: {invalid_required}"
        )
    if not glibc_versions:
        raise ML2DeploymentError("RustNet library declares no GLIBC symbol versions")
    actual_maximum = max(
        glibc_versions, key=lambda item: _glibc_version(item, "ELF GLIBC version")
    )
    if _glibc_version(actual_maximum, "ELF maximum GLIBC") != maximum:
        raise ML2DeploymentError("library maximum_glibc differs from ELF symbol versions")


def _reject_symlink_components(root: Path, parts: Sequence[str], label: str) -> None:
    current = root
    for part in parts:
        current /= part
        if current.is_symlink():
            raise ML2DeploymentError(f"{label} path contains a symlink")


def _path_from_root(root: Path, relative: Any, expected: str, label: str) -> Path:
    if relative != expected:
        raise ML2DeploymentError(f"{label} path must be exactly {expected!r}")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or str(pure) != relative:
        raise ML2DeploymentError(f"{label} path is not a safe package-relative path")
    _reject_symlink_components(root, pure.parts, label)
    candidate = root.joinpath(*pure.parts)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ML2DeploymentError(f"{label} is missing or escapes the package root") from exc
    if not resolved.is_file():
        raise ML2DeploymentError(f"{label} must be a regular file")
    return resolved


def _manifest_path(root: Path, relative: Any, label: str) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ML2DeploymentError(f"{label} path must be a non-empty string")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or str(pure) != relative:
        raise ML2DeploymentError(f"{label} path is not a safe canonical relative path")
    _reject_symlink_components(root, pure.parts, label)
    candidate = root.joinpath(*pure.parts)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ML2DeploymentError(f"{label} is missing or escapes the package root") from exc
    if not resolved.is_file():
        raise ML2DeploymentError(f"{label} must be a regular file")
    return resolved


def _read_bounded(path: Path, maximum: int, label: str) -> bytes:
    try:
        size = path.stat().st_size
        if size < 1 or size > maximum:
            raise ML2DeploymentError(f"{label} size is outside 1..{maximum} bytes")
        return path.read_bytes()
    except ML2DeploymentError:
        raise
    except OSError as exc:
        raise ML2DeploymentError(f"cannot read {label}: {exc}") from exc


def _sidecar_location(
    package_root: str | os.PathLike[str] | None,
    sidecar_path: str | os.PathLike[str] | None,
) -> tuple[Path, Path]:
    if sidecar_path is not None:
        supplied = Path(os.fspath(sidecar_path)).expanduser()
        if supplied.is_symlink():
            raise ML2DeploymentError("deployment sidecar must not be a symlink")
        try:
            sidecar = supplied.resolve(strict=True)
        except OSError as exc:
            raise ML2DeploymentError(f"deployment sidecar does not exist: {supplied}") from exc
        inferred_root = sidecar.parent.parent
        root = inferred_root if package_root is None else Path(os.fspath(package_root)).expanduser().resolve()
    else:
        root = (
            Path(__file__).resolve().parents[1]
            if package_root is None
            else Path(os.fspath(package_root)).expanduser().resolve()
        )
        runtime_root = root / ML2_RUNTIME_DIR
        matches = sorted(runtime_root.glob("deployment.*.json")) if runtime_root.is_dir() else []
        matches = [path for path in matches if _SIDECAR_RE.fullmatch(path.name)]
        if len(matches) != 1:
            raise ML2DeploymentError(
                f"expected exactly one content-addressed ML2 sidecar, found {len(matches)}"
            )
        sidecar = matches[0].resolve()
    try:
        root = root.resolve(strict=True)
        sidecar.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ML2DeploymentError("deployment sidecar is outside the package root") from exc
    if sidecar.parent != root / ML2_RUNTIME_DIR or not sidecar.is_file():
        raise ML2DeploymentError("deployment sidecar must be a file directly under ml2_runtime")
    if _SIDECAR_RE.fullmatch(sidecar.name) is None:
        raise ML2DeploymentError("deployment sidecar name is not content-addressed")
    return root, sidecar


def _module_origin(module: Any, root: Path, relative: str, label: str) -> None:
    origin = getattr(module, "__file__", None)
    try:
        actual = Path(origin).resolve(strict=True) if isinstance(origin, str) else None
        expected = (root / relative).resolve(strict=True)
    except OSError as exc:
        raise ML2DeploymentError(f"cannot resolve {label} module origin") from exc
    if actual != expected:
        raise ML2DeploymentError(
            f"{label} module origin mismatch: expected {expected}, loaded {actual}"
        )


def _matches_import_prefix(name: str) -> bool:
    return any(name == prefix or name.startswith(f"{prefix}.") for prefix in _IMPORT_PREFIXES)


def _synthetic_package(name: str, path: Path) -> ModuleType:
    module = ModuleType(name)
    module.__package__ = name
    module.__path__ = [str(path)]  # type: ignore[attr-defined]
    return module


def _assert_loaded_tree_under_root(root: Path, names_before: set[str]) -> None:
    for name in set(sys.modules).difference(names_before):
        if not _matches_import_prefix(name):
            continue
        module = sys.modules.get(name)
        origin = getattr(module, "__file__", None)
        if origin is None:
            continue
        try:
            Path(origin).resolve(strict=True).relative_to(root)
        except (OSError, ValueError) as exc:
            raise ML2DeploymentError(
                f"verified package import {name!r} escaped package_root: {origin}"
            ) from exc


def _import_verified_modules(root: Path) -> _VerifiedModules:
    """Load the policy stack from ``root``, rejecting ambient module capture."""

    with _IMPORT_LOCK:
        # In an extracted flat package the currently executing runtime already
        # belongs to the verified root.  Preserve that package identity so its
        # LivePublicState/PublicState classes remain identical for callers.
        try:
            executing_under_root = Path(__file__).resolve().is_relative_to(root)
        except (OSError, ValueError):
            executing_under_root = False
        if executing_under_root:
            current_name = __name__
            for name in tuple(sys.modules):
                if not _matches_import_prefix(name):
                    continue
                if name in {"runtime", current_name}:
                    continue
                sys.modules.pop(name, None)
            sys.modules["tools"] = _synthetic_package("tools", root / "tools")
            sys.modules["core"] = _synthetic_package("core", root / "core")
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            importlib.invalidate_caches()
            try:
                adapter = import_module("runtime.ml2_live_adapter")
                compiler = import_module("tools.ml2.data.candidate_compiler")
                contract = import_module("tools.ml2.data.contract")
                wrapper_module = import_module("tools.ml2.rustnet.ctypes_wrapper")
                _module_origin(adapter, root, "runtime/ml2_live_adapter.py", "live adapter")
                _module_origin(
                    compiler,
                    root,
                    "tools/ml2/data/candidate_compiler.py",
                    "candidate compiler",
                )
                _module_origin(contract, root, "tools/ml2/data/contract.py", "state contract")
                _module_origin(
                    wrapper_module,
                    root,
                    "tools/ml2/rustnet/ctypes_wrapper.py",
                    "RustNet wrapper",
                )
                return _VerifiedModules(
                    adapter,
                    compiler,
                    contract,
                    wrapper_module.RustnetPointerValue,
                    {},
                )
            except (ImportError, AttributeError, ValueError) as exc:
                raise ML2DeploymentError(
                    f"cannot import verified ML2 modules from package_root: {exc}"
                ) from exc

        # Repository-side verification of an extracted flat package needs a
        # temporary isolated module graph.  Restore the caller's graph exactly
        # after retaining direct references to the verified modules.
        saved_path = list(sys.path)
        saved_modules = {
            name: module for name, module in sys.modules.items() if _matches_import_prefix(name)
        }
        names_before = set(sys.modules).difference(saved_modules)
        for name in saved_modules:
            sys.modules.pop(name, None)
        sys.modules["tools"] = _synthetic_package("tools", root / "tools")
        sys.modules["core"] = _synthetic_package("core", root / "core")
        sys.modules["runtime"] = _synthetic_package("runtime", root / "runtime")
        sys.path[:] = [str(root)] + [
            entry
            for entry in saved_path
            if entry
            and not (
                (Path(entry).resolve() / "algos" / "hybrid_clean").is_dir()
                or (Path(entry).resolve() / "tools" / "ml2").is_dir()
            )
        ]
        importlib.invalidate_caches()
        try:
            adapter = import_module("runtime.ml2_live_adapter")
            compiler = import_module("tools.ml2.data.candidate_compiler")
            contract = import_module("tools.ml2.data.contract")
            wrapper_module = import_module("tools.ml2.rustnet.ctypes_wrapper")
            _assert_loaded_tree_under_root(root, names_before)
            _module_origin(adapter, root, "runtime/ml2_live_adapter.py", "live adapter")
            _module_origin(
                compiler,
                root,
                "tools/ml2/data/candidate_compiler.py",
                "candidate compiler",
            )
            _module_origin(contract, root, "tools/ml2/data/contract.py", "state contract")
            _module_origin(
                wrapper_module,
                root,
                "tools/ml2/rustnet/ctypes_wrapper.py",
                "RustNet wrapper",
            )
            result = _VerifiedModules(
                adapter,
                compiler,
                contract,
                wrapper_module.RustnetPointerValue,
                {
                    name: module
                    for name, module in sys.modules.items()
                    if _matches_import_prefix(name) and isinstance(module, ModuleType)
                },
            )
        except (ImportError, AttributeError, ValueError) as exc:
            raise ML2DeploymentError(
                f"cannot import verified ML2 modules from package_root: {exc}"
            ) from exc
        finally:
            for name in tuple(sys.modules):
                if _matches_import_prefix(name):
                    sys.modules.pop(name, None)
            sys.modules.update(saved_modules)
            sys.path[:] = saved_path
            importlib.invalidate_caches()
        return result


@contextmanager
def _verified_module_graph(
    root: Path, graph: Mapping[str, ModuleType]
):
    """Temporarily reactivate an isolated verified graph for lazy imports."""

    if not graph:
        yield
        return
    with _IMPORT_LOCK:
        saved_path = list(sys.path)
        saved_modules = {
            name: module for name, module in sys.modules.items() if _matches_import_prefix(name)
        }
        for name in saved_modules:
            sys.modules.pop(name, None)
        sys.modules.update(graph)
        sys.path.insert(0, str(root))
        importlib.invalidate_caches()
        try:
            yield
        finally:
            for name in tuple(sys.modules):
                if _matches_import_prefix(name):
                    sys.modules.pop(name, None)
            sys.modules.update(saved_modules)
            sys.path[:] = saved_path
            importlib.invalidate_caches()


def _verify_deployment(
    package_root: str | os.PathLike[str] | None,
    sidecar_path: str | os.PathLike[str] | None,
    *,
    expected_sidecar_sha256: str | None,
) -> tuple[ML2Deployment, Any, _VerifiedModules]:
    if sidecar_path is not None and expected_sidecar_sha256 is None:
        raise ML2DeploymentError(
            "explicit sidecar activation requires expected_sidecar_sha256 from a trusted source"
        )
    expected_sidecar = (
        None
        if expected_sidecar_sha256 is None
        else _digest(expected_sidecar_sha256, "expected_sidecar_sha256")
    )
    root, sidecar = _sidecar_location(package_root, sidecar_path)
    raw = _read_bounded(sidecar, _SIDECAR_MAX_BYTES, "deployment sidecar")
    match = _SIDECAR_RE.fullmatch(sidecar.name)
    assert match is not None
    sidecar_digest = _sha256_bytes(raw)
    if not hmac.compare_digest(sidecar_digest, match.group(1)):
        raise ML2DeploymentError("deployment sidecar filename hash mismatch")
    if expected_sidecar is not None and not hmac.compare_digest(
        sidecar_digest, expected_sidecar
    ):
        raise ML2DeploymentError("deployment sidecar differs from trusted expected SHA-256")
    payload = _strict_json(raw, "deployment sidecar")
    if raw != _canonical_json_bytes(payload, newline=True):
        raise ML2DeploymentError("deployment sidecar bytes are not canonical package JSON")
    top = _exact_mapping(
        payload,
        {
            "schema_version",
            "deployment_status",
            "model",
            "library",
            "catalog",
            "compiler",
            "runtime",
            "archive_policy",
        },
        "deployment sidecar",
    )
    if top.get("schema_version") != ML2_DEPLOYMENT_SCHEMA_VERSION:
        raise ML2DeploymentError("deployment sidecar schema version mismatch")

    status = _exact_mapping(
        top.get("deployment_status"),
        {"live_behavior_switch", "submission_ready", "purpose"},
        "deployment_status",
    )
    if status.get("live_behavior_switch") is not False:
        raise ML2DeploymentError("ML2 deployment must declare live_behavior_switch=false")
    if status.get("submission_ready") is not False:
        raise ML2DeploymentError("ML2 deployment unexpectedly declares submission_ready=true")
    if status.get("purpose") != "opt_in_packaging_and_deploy_closure_validation_only":
        raise ML2DeploymentError("ML2 deployment purpose mismatch")

    model = _exact_mapping(
        top.get("model"),
        {"path", "sha256", "size_bytes", "format", "model_version"},
        "model",
    )
    library = _exact_mapping(
        top.get("library"),
        {
            "path",
            "sha256",
            "size_bytes",
            "platform",
            "required_symbols",
            "maximum_glibc",
            "allowed_maximum_glibc",
        },
        "library",
    )
    catalog_info = _exact_mapping(
        top.get("catalog"),
        {
            "path",
            "sha256",
            "content_sha256",
            "catalog_id",
            "catalog_version",
            "template_ids",
            "template_order_sha256",
        },
        "catalog",
    )
    compiler = _exact_mapping(
        top.get("compiler"),
        {
            "name",
            "version",
            "base_grammar_version",
            "support_schema_version",
            "public_state_version",
            "candidate_order",
            "cap",
            "base_width",
            "source_sha256",
            "source_manifest",
        },
        "compiler",
    )
    runtime = _exact_mapping(top.get("runtime"), {"wrapper", "stdlib_only"}, "runtime")
    archive = _exact_mapping(
        top.get("archive_policy"), {"size_relation", "maximum_bytes"}, "archive_policy"
    )
    if runtime.get("wrapper") != "tools/ml2/rustnet/ctypes_wrapper.py":
        raise ML2DeploymentError("deployment wrapper path mismatch")
    if runtime.get("stdlib_only") is not True:
        raise ML2DeploymentError("deployment runtime must be stdlib-only")
    if archive.get("size_relation") != "strictly_less_than" or archive.get("maximum_bytes") != _ARCHIVE_MAX_BYTES:
        raise ML2DeploymentError("deployment archive policy mismatch")

    artifact_path = _path_from_root(root, model.get("path"), ML2_ARTIFACT_PATH, "model")
    library_path = _path_from_root(root, library.get("path"), ML2_LIBRARY_PATH, "library")
    catalog_path = _path_from_root(root, catalog_info.get("path"), ML2_CATALOG_PATH, "catalog")
    artifact_sha = _digest(model.get("sha256"), "model.sha256")
    library_sha = _digest(library.get("sha256"), "library.sha256")
    catalog_file_sha = _digest(catalog_info.get("sha256"), "catalog.sha256")
    catalog_content_sha = _digest(catalog_info.get("content_sha256"), "catalog.content_sha256")
    _string(model.get("format"), "model.format")
    _string(model.get("model_version"), "model.model_version")
    if library.get("platform") != "linux-x86_64":
        raise ML2DeploymentError("deployment library platform must be linux-x86_64")
    if library.get("required_symbols") != list(_REQUIRED_SYMBOLS):
        raise ML2DeploymentError("deployment library symbol list mismatch")
    maximum_glibc = _string(library.get("maximum_glibc"), "library.maximum_glibc")
    allowed_glibc = _string(
        library.get("allowed_maximum_glibc"), "library.allowed_maximum_glibc"
    )

    for info, path, digest, label in (
        (model, artifact_path, artifact_sha, "model"),
        (library, library_path, library_sha, "library"),
    ):
        declared_size = _strict_int(info.get("size_bytes"), f"{label}.size_bytes", minimum=1)
        if declared_size > _ASSET_MAX_BYTES or path.stat().st_size != declared_size:
            raise ML2DeploymentError(f"{label} size mismatch")
        if not hmac.compare_digest(_sha256_file(path), digest):
            raise ML2DeploymentError(f"{label} SHA-256 mismatch")
    if not hmac.compare_digest(_sha256_file(catalog_path), catalog_file_sha):
        raise ML2DeploymentError("catalog file SHA-256 mismatch")
    _verify_linux_library(library_path, maximum_glibc, allowed_glibc)

    source_manifest = compiler.get("source_manifest")
    if not isinstance(source_manifest, Mapping) or not source_manifest:
        raise ML2DeploymentError("compiler.source_manifest must be a non-empty object")
    if not all(isinstance(key, str) for key in source_manifest):
        raise ML2DeploymentError("compiler.source_manifest keys must be strings")
    missing_sources = _REQUIRED_SOURCE_PATHS.difference(source_manifest)
    if missing_sources:
        raise ML2DeploymentError(f"compiler source manifest is missing {sorted(missing_sources)}")
    for relative, expected_digest in source_manifest.items():
        source_digest = _digest(expected_digest, f"compiler.source_manifest[{relative!r}]")
        source_path = _manifest_path(root, relative, f"compiler source {relative!r}")
        if not hmac.compare_digest(_sha256_file(source_path), source_digest):
            raise ML2DeploymentError(f"compiler source hash mismatch: {relative}")
    source_sha = _digest(compiler.get("source_sha256"), "compiler.source_sha256")
    if not hmac.compare_digest(_sha256_json(dict(source_manifest)), source_sha):
        raise ML2DeploymentError("compiler source manifest checksum mismatch")

    verified_modules = _import_verified_modules(root)
    compiler_module = verified_modules.compiler
    expected_compiler = {
        "name": "COMPILER_NAME",
        "version": "COMPILER_VERSION",
        "base_grammar_version": "BASE_GRAMMAR_VERSION",
        "support_schema_version": "SUPPORT_SCHEMA_VERSION",
        "candidate_order": "ORDERING_VERSION",
    }
    for sidecar_key, attribute in expected_compiler.items():
        if compiler.get(sidecar_key) != getattr(compiler_module, attribute, None):
            raise ML2DeploymentError(f"compiler {sidecar_key} differs from deployed source")
    contract_module = verified_modules.contract
    if compiler.get("public_state_version") != getattr(contract_module, "PUBLIC_STATE_VERSION", None):
        raise ML2DeploymentError("compiler public-state version differs from deployed source")
    if compiler.get("cap") != ML2_MAX_CANDIDATES or getattr(compiler_module, "MAX_CAP", None) != ML2_MAX_CANDIDATES:
        raise ML2DeploymentError("compiler/deployment cap must be exactly 64")
    if compiler.get("base_width") != ML2_BASE_WIDTH or getattr(compiler_module, "DEFAULT_BASE_WIDTH", None) != ML2_BASE_WIDTH:
        raise ML2DeploymentError("compiler/deployment base width must be exactly 12")

    catalog_raw = _read_bounded(catalog_path, _SIDECAR_MAX_BYTES, "candidate catalog")
    catalog_mapping = _strict_json(catalog_raw, "candidate catalog")
    try:
        catalog = compiler_module.CandidateCatalog.from_mapping(catalog_mapping)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ML2DeploymentError(f"candidate catalog is invalid: {exc}") from exc
    if catalog.sha256 != catalog_content_sha:
        raise ML2DeploymentError("catalog content SHA-256 mismatch")
    if catalog.catalog_id != catalog_info.get("catalog_id") or catalog.catalog_version != catalog_info.get("catalog_version"):
        raise ML2DeploymentError("catalog identity differs from sidecar")
    template_ids = [template.template_id for template in catalog.templates]
    if catalog_info.get("template_ids") != template_ids:
        raise ML2DeploymentError("catalog template order differs from sidecar")
    template_order_sha = _digest(
        catalog_info.get("template_order_sha256"), "catalog.template_order_sha256"
    )
    if not hmac.compare_digest(_sha256_json(template_ids), template_order_sha):
        raise ML2DeploymentError("catalog template-order checksum mismatch")

    # Exercise the live adapter's own loader too; its parsed content binding is
    # part of the runtime boundary and catches adapter/package drift early.
    load_catalog = getattr(verified_modules.adapter, "load_frozen_catalog", None)
    if callable(load_catalog):
        try:
            loaded = load_catalog(
                catalog_path,
                expected_catalog_sha256=catalog_content_sha,
                expected_file_sha256=catalog_file_sha,
            )
        except Exception as exc:
            raise ML2DeploymentError(f"live adapter rejected the frozen catalog: {exc}") from exc
        if getattr(loaded, "sha256", None) != catalog_content_sha:
            raise ML2DeploymentError("live adapter loaded a different catalog")

    return (
        ML2Deployment(
            package_root=root,
            sidecar_path=sidecar,
            sidecar_sha256=sidecar_digest,
            artifact_path=artifact_path,
            artifact_sha256=artifact_sha,
            library_path=library_path,
            library_sha256=library_sha,
            catalog_path=catalog_path,
            catalog_file_sha256=catalog_file_sha,
            catalog_content_sha256=catalog_content_sha,
            compiler_source_sha256=source_sha,
            candidate_order=_string(compiler.get("candidate_order"), "compiler.candidate_order"),
        ),
        catalog,
        verified_modules,
    )


def discover_ml2_sidecar(
    package_root: str | os.PathLike[str] | None = None,
) -> Path:
    """Return the sole content-addressed sidecar without loading native code.

    Discovery proves self-consistency inside ``package_root``; it does not
    authenticate that root.  Supply ``expected_sidecar_sha256`` when loading
    if the digest is available from a separate trusted channel.
    """

    _, sidecar = _sidecar_location(package_root, None)
    return sidecar


def _finite_tuple(value: Any, expected: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ML2PolicyRuntimeError(f"{label} must be a numeric sequence")
    if len(value) != expected:
        raise ML2PolicyRuntimeError(f"{label} has {len(value)} values, expected {expected}")
    result: list[float] = []
    for index, raw in enumerate(value):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ML2PolicyRuntimeError(f"{label}[{index}] is not a real number")
        number = float(raw)
        if not math.isfinite(number):
            raise ML2PolicyRuntimeError(f"{label}[{index}] is not finite")
        result.append(number)
    return tuple(result)


def _flatten_planes(value: Any, outer: int, planes: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)) or len(value) != outer:
        raise ML2PolicyRuntimeError(f"{label} outer count must be {outer}")
    flattened: list[float] = []
    for oi, plane_set in enumerate(value):
        if not isinstance(plane_set, Sequence) or len(plane_set) != planes:
            raise ML2PolicyRuntimeError(f"{label}[{oi}] must contain {planes} planes")
        for pi, plane in enumerate(plane_set):
            if not isinstance(plane, Sequence) or len(plane) != _BOARD_SIZE:
                raise ML2PolicyRuntimeError(f"{label}[{oi}][{pi}] must contain 28 rows")
            for yi, row in enumerate(plane):
                if not isinstance(row, Sequence) or len(row) != _BOARD_SIZE:
                    raise ML2PolicyRuntimeError(
                        f"{label}[{oi}][{pi}][{yi}] must contain 28 values"
                    )
                for xi, raw in enumerate(row):
                    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                        raise ML2PolicyRuntimeError(
                            f"{label}[{oi}][{pi}][{yi}][{xi}] is not a real number"
                        )
                    number = float(raw)
                    if not math.isfinite(number):
                        raise ML2PolicyRuntimeError(
                            f"{label}[{oi}][{pi}][{yi}][{xi}] is not finite"
                        )
                    flattened.append(number)
    return tuple(flattened)


def _probabilities(values: tuple[float, ...], label: str) -> None:
    if any(value < 0.0 or value > 1.0 for value in values):
        raise ML2PolicyRuntimeError(f"{label} contains a value outside [0,1]")
    total = sum(values)
    if not math.isfinite(total) or abs(total - 1.0) > 1.0e-5:
        raise ML2PolicyRuntimeError(f"{label} is not normalized")


def _duration(start: float, end: float) -> float:
    elapsed = end - start
    return elapsed if math.isfinite(elapsed) and elapsed >= 0.0 else 0.0


def _copied_boundary(value: Any, label: str) -> tuple[Any, Any]:
    """Return independent call/snapshot copies of one caller-owned input."""

    try:
        call_value = copy.deepcopy(value)
        snapshot = copy.deepcopy(value)
    except Exception as exc:
        raise ML2PolicyRuntimeError(f"{label} cannot be safely copied") from exc
    if call_value is value and isinstance(value, (Mapping, list, set, bytearray)):
        raise ML2PolicyRuntimeError(f"{label} did not produce an isolated copy")
    return call_value, snapshot


def _verify_caller_input_unchanged(value: Any, snapshot: Any, label: str) -> None:
    try:
        unchanged = value == snapshot
    except Exception as exc:
        raise ML2PolicyRuntimeError(f"{label} cannot be checked for mutation") from exc
    if type(unchanged) is not bool or not unchanged:
        raise ML2PolicyRuntimeError(f"{label} changed during ML2 compilation")


class ML2PolicyRuntime:
    """One checksum-pinned, serialized ML2 pointer-policy runtime.

    Passing ``sidecar_path`` is an explicit activation and therefore requires
    an externally obtained ``expected_sidecar_sha256``.  Package-root
    discovery may omit it for local package boot, where the package root is
    necessarily the trust anchor rather than the content-addressed filename.
    """

    def __init__(
        self,
        *,
        package_root: str | os.PathLike[str] | None = None,
        sidecar_path: str | os.PathLike[str] | None = None,
        expected_sidecar_sha256: str | None = None,
        adapter: Any | None = None,
        wrapper: Any | None = None,
        wrapper_class: Any | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not callable(clock):
            raise ML2DeploymentError("clock must be callable")
        self.deployment, self.catalog, verified_modules = _verify_deployment(
            package_root,
            sidecar_path,
            expected_sidecar_sha256=expected_sidecar_sha256,
        )
        self._adapter = verified_modules.adapter if adapter is None else adapter
        self._module_graph = verified_modules.module_graph
        if wrapper is not None and wrapper_class is not None:
            raise ML2DeploymentError("provide wrapper or wrapper_class, not both")
        if wrapper is None:
            wrapper_type = (
                verified_modules.wrapper_class if wrapper_class is None else wrapper_class
            )
            load = getattr(wrapper_type, "load", None)
            if not callable(load):
                raise ML2DeploymentError("RustnetPointerValue class must expose load()")
            try:
                wrapper = load(
                    artifact_path=self.deployment.artifact_path,
                    artifact_sha256=self.deployment.artifact_sha256,
                    library_path=self.deployment.library_path,
                    library_sha256=self.deployment.library_sha256,
                )
            except Exception as exc:
                raise ML2DeploymentError(f"cannot load checksum-pinned RustNet: {exc}") from exc
        if not callable(getattr(wrapper, "infer", None)):
            raise ML2DeploymentError("RustNet wrapper must expose infer()")
        self._wrapper = wrapper
        self._clock = clock
        self._lock = threading.RLock()
        self._closed = False

    @classmethod
    def load(cls, **kwargs: Any) -> "ML2PolicyRuntime":
        """Explicit constructor alias emphasizing that native loading is opt-in."""

        return cls(**kwargs)

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            close = getattr(self._wrapper, "close", None)
            if callable(close):
                close()
            self._closed = True

    def __enter__(self) -> "ML2PolicyRuntime":
        if self.closed:
            raise ML2PolicyRuntimeError("ML2 policy runtime is closed")
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _traceback: Any) -> None:
        self.close()

    def _now(self) -> float:
        try:
            value = float(self._clock())
        except (TypeError, ValueError, OverflowError) as exc:
            raise ML2PolicyRuntimeError("monotonic clock returned an invalid value") from exc
        if not math.isfinite(value):
            raise ML2PolicyRuntimeError("monotonic clock returned a non-finite value")
        return value

    def _deadline(self, deadline: float | None) -> None:
        if deadline is None:
            return
        if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
            raise ML2PolicyRuntimeError("deadline must be a finite monotonic timestamp")
        absolute = float(deadline)
        if not math.isfinite(absolute):
            raise ML2PolicyRuntimeError("deadline must be a finite monotonic timestamp")
        if self._now() >= absolute:
            raise ML2PolicyDeadlineExceeded("ML2 policy deadline exceeded")

    def select(
        self,
        public_state: Any,
        cfg: Mapping[str, Any],
        actor: int,
        mirror: bool,
        history: Mapping[str, Any] | Sequence[Any] | None = None,
        deadline: float | None = None,
    ) -> ML2PolicyDecision:
        """Compile and score the exact legal support without mutating gamelib.

        The deadline is checked immediately before and after the synchronous
        native call.  ``ctypes`` cannot safely preempt an in-flight function;
        therefore a call that finishes after the deadline is rejected, but a
        hung native library must be handled by an outer process watchdog.
        """

        if not isinstance(cfg, Mapping):
            raise ML2PolicyRuntimeError("cfg must be a mapping")
        if type(actor) is not int or actor not in (1, 2):
            raise ML2PolicyRuntimeError("actor must be integer player 1 or 2")
        if not isinstance(mirror, bool):
            raise ML2PolicyRuntimeError("mirror must be boolean")
        with self._lock:
            if self._closed:
                raise ML2PolicyRuntimeError("ML2 policy runtime is closed")
            total_start = self._now()
            self._deadline(deadline)
            compile_start = self._now()
            state_input, state_snapshot = _copied_boundary(public_state, "public_state")
            cfg_input, cfg_snapshot = _copied_boundary(cfg, "cfg")
            history_input, history_snapshot = _copied_boundary(history, "history")
            prepare = getattr(self._adapter, "prepare_ml2_live_batch", None)
            if not callable(prepare):
                prepare = getattr(self._adapter, "prepare_live_batch", None)
            if not callable(prepare):
                raise ML2PolicyRuntimeError("live adapter has no ML2 batch compiler")
            try:
                with _verified_module_graph(
                    self.deployment.package_root, self._module_graph
                ):
                    batch = prepare(
                        state_input,
                        history_input,
                        actor,
                        mirror,
                        cfg_input,
                        self.deployment.catalog_path,
                        expected_catalog_sha256=self.deployment.catalog_content_sha256,
                        expected_catalog_file_sha256=self.deployment.catalog_file_sha256,
                        deadline=deadline,
                    )
            except Exception as exc:
                if getattr(exc, "_terminal_deadline", False):
                    raise ML2PolicyDeadlineExceeded("ML2 policy deadline exceeded during compile") from exc
                raise ML2PolicyRuntimeError(f"ML2 live compilation failed closed: {exc}") from exc
            _verify_caller_input_unchanged(public_state, state_snapshot, "public_state")
            _verify_caller_input_unchanged(cfg, cfg_snapshot, "cfg")
            _verify_caller_input_unchanged(history, history_snapshot, "history")
            compile_end = self._now()
            self._deadline(deadline)

            support = getattr(batch, "support", None)
            feature = getattr(batch, "canonical_state", None)
            if support is None or not isinstance(feature, Mapping):
                raise ML2PolicyRuntimeError("live adapter returned an invalid batch")
            if getattr(support, "cap", None) != ML2_MAX_CANDIDATES:
                raise ML2PolicyRuntimeError("compiled support cap differs from 64")
            if getattr(support, "base_width", None) != ML2_BASE_WIDTH:
                raise ML2PolicyRuntimeError("compiled support base width differs from 12")
            if getattr(support, "actor", None) != actor or getattr(support, "mirror", None) is not mirror:
                raise ML2PolicyRuntimeError("compiled support frame differs from the request")

            state_planes = _flatten_planes(
                [feature.get("tensor")], 1, _STATE_PLANES, "state tensor"
            )
            state_scalars = _finite_tuple(
                feature.get("scalars"), _STATE_SCALARS, "state scalars"
            )
            action_tensors = getattr(support, "action_tensors", None)
            if not callable(action_tensors):
                raise ML2PolicyRuntimeError("compiled support has no action tensors")
            try:
                with _verified_module_graph(
                    self.deployment.package_root, self._module_graph
                ):
                    candidate_plane_rows, candidate_scalar_rows, tensor_hashes = (
                        action_tensors()
                    )
                    support_hashes = tuple(support.hashes)
            except Exception as exc:
                raise ML2PolicyRuntimeError(f"candidate tensor materialization failed closed: {exc}") from exc
            count = len(support_hashes)
            if not 1 <= count <= ML2_MAX_CANDIDATES:
                raise ML2PolicyRuntimeError("compiled candidate count must be in 1..64")
            if tuple(tensor_hashes) != support_hashes:
                raise ML2PolicyRuntimeError("candidate tensor order/hash differs from support")
            if len(set(support_hashes)) != count or any(
                not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None
                for value in support_hashes
            ):
                raise ML2PolicyRuntimeError("compiled support hashes are invalid or duplicated")
            candidate_planes = _flatten_planes(
                candidate_plane_rows, count, _ACTION_PLANES, "candidate tensors"
            )
            if not isinstance(candidate_scalar_rows, Sequence) or len(candidate_scalar_rows) != count:
                raise ML2PolicyRuntimeError("candidate scalar row count differs from support")
            candidate_scalars = tuple(
                number
                for index, row in enumerate(candidate_scalar_rows)
                for number in _finite_tuple(row, _ACTION_SCALARS, f"candidate scalars[{index}]")
            )
            self._deadline(deadline)

            inference_start = self._now()
            try:
                output = self._wrapper.infer(
                    state_planes=state_planes,
                    state_scalars=state_scalars,
                    candidate_planes=candidate_planes,
                    candidate_scalars=candidate_scalars,
                )
            except Exception as exc:
                if getattr(exc, "_terminal_deadline", False):
                    raise ML2PolicyDeadlineExceeded("ML2 policy deadline exceeded during inference") from exc
                raise ML2PolicyRuntimeError(f"RustNet inference failed closed: {exc}") from exc
            inference_end = self._now()
            self._deadline(deadline)

            wdl_logits = _finite_tuple(getattr(output, "wdl_logits", None), 3, "WDL logits")
            wdl_probabilities = _finite_tuple(
                getattr(output, "wdl_probabilities", None), 3, "WDL probabilities"
            )
            value_tuple = _finite_tuple((getattr(output, "value", None),), 1, "value")
            value = value_tuple[0]
            pointer_logits = _finite_tuple(
                getattr(output, "pointer_logits", None), count, "pointer logits"
            )
            pointer_probabilities = _finite_tuple(
                getattr(output, "pointer_probabilities", None), count, "pointer probabilities"
            )
            if value < -1.0 or value > 1.0:
                raise ML2PolicyRuntimeError("RustNet value is outside [-1,1]")
            _probabilities(wdl_probabilities, "WDL probabilities")
            _probabilities(pointer_probabilities, "pointer probabilities")
            selected_index = getattr(output, "selected_index", None)
            if type(selected_index) is not int or not 0 <= selected_index < count:
                raise ML2PolicyRuntimeError("RustNet selected index is outside support")

            # Re-read authoritative hashes after inference so a malicious or
            # broken injected wrapper cannot swap support behind the index.
            with _verified_module_graph(
                self.deployment.package_root, self._module_graph
            ):
                if tuple(support.hashes) != support_hashes:
                    raise ML2PolicyRuntimeError(
                        "compiled support hashes changed during inference"
                    )
                selected_hash = support_hashes[selected_index]
                try:
                    ml2_action = support.actions[selected_index]
                    action_hash = ml2_action.action_hash
                except (
                    AttributeError,
                    IndexError,
                    TypeError,
                    ValueError,
                    ArithmeticError,
                ) as exc:
                    raise ML2PolicyRuntimeError("selected ML2 action is invalid") from exc
                if (
                    not isinstance(action_hash, str)
                    or _SHA256_RE.fullmatch(action_hash) is None
                    or not hmac.compare_digest(action_hash, selected_hash)
                ):
                    raise ML2PolicyRuntimeError(
                        "selected ML2 action hash differs from support"
                    )
                selection_factory = getattr(batch, "selection", None)
                if not callable(selection_factory):
                    raise ML2PolicyRuntimeError("live batch cannot bind a selected index")
                try:
                    selection = selection_factory(selected_index, deadline=deadline)
                    if getattr(selection, "action_hash", None) != selected_hash:
                        raise ML2PolicyRuntimeError(
                            "bound selection hash differs from support"
                        )
                    resolve = getattr(self._adapter, "resolve_ml2_selection", None)
                    if not callable(resolve):
                        resolve = getattr(self._adapter, "resolve_selection", None)
                    if not callable(resolve):
                        raise ML2PolicyRuntimeError(
                            "live adapter cannot resolve a selection"
                        )
                    hybrid_action = resolve(batch, selection, deadline=deadline)
                except ML2PolicyRuntimeError:
                    raise
                except Exception as exc:
                    if getattr(exc, "_terminal_deadline", False):
                        raise ML2PolicyDeadlineExceeded(
                            "ML2 policy deadline exceeded during resolve"
                        ) from exc
                    raise ML2PolicyRuntimeError(
                        f"selected action resolution failed closed: {exc}"
                    ) from exc
                order_sha = getattr(support, "order_sha256", None)
                state_context_sha = getattr(support, "state_context_sha256", None)
                catalog_sha = getattr(support, "catalog_sha256", None)
            total_end = self._now()
            self._deadline(deadline)

            if order_sha != _sha256_json(list(support_hashes)):
                raise ML2PolicyRuntimeError("compiled candidate order checksum mismatch")
            if not isinstance(state_context_sha, str) or _SHA256_RE.fullmatch(state_context_sha) is None:
                raise ML2PolicyRuntimeError("compiled state-context checksum is invalid")
            if catalog_sha != self.deployment.catalog_content_sha256:
                raise ML2PolicyRuntimeError("compiled support catalog checksum mismatch")

            return ML2PolicyDecision(
                ml2_action=ml2_action,
                hybrid_action=hybrid_action,
                selected_index=selected_index,
                action_hash=selected_hash,
                candidate_hashes=support_hashes,
                order_sha256=order_sha,
                state_context_sha256=state_context_sha,
                catalog_sha256=catalog_sha,
                sidecar_sha256=self.deployment.sidecar_sha256,
                artifact_sha256=self.deployment.artifact_sha256,
                library_sha256=self.deployment.library_sha256,
                value=value,
                wdl_logits=(wdl_logits[0], wdl_logits[1], wdl_logits[2]),
                wdl_probabilities=(
                    wdl_probabilities[0],
                    wdl_probabilities[1],
                    wdl_probabilities[2],
                ),
                pointer_logits=pointer_logits,
                pointer_probabilities=pointer_probabilities,
                timing=ML2PolicyTiming(
                    compile_seconds=_duration(compile_start, compile_end),
                    inference_seconds=_duration(inference_start, inference_end),
                    total_seconds=_duration(total_start, total_end),
                ),
            )


def load_ml2_policy_runtime(**kwargs: Any) -> ML2PolicyRuntime:
    """Explicit factory for callers that prefer a function boundary."""

    return ML2PolicyRuntime(**kwargs)


__all__ = [
    "ML2Deployment",
    "ML2DeploymentError",
    "ML2PolicyDeadlineExceeded",
    "ML2PolicyDecision",
    "ML2PolicyRuntime",
    "ML2PolicyRuntimeError",
    "ML2PolicyTiming",
    "discover_ml2_sidecar",
    "load_ml2_policy_runtime",
]
