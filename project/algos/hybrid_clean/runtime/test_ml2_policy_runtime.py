from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

from algos.hybrid_clean.runtime.ml2_policy_runtime import (
    ML2DeploymentError,
    ML2PolicyDeadlineExceeded,
    ML2PolicyRuntime,
    ML2PolicyRuntimeError,
    _verify_linux_library,
    discover_ml2_sidecar,
)
from tools.ml2.data import candidate_compiler
from tools.ml2.data.contract import PUBLIC_STATE_VERSION
from tools.ml2.data.util import sha256_json


ROOT = Path(__file__).resolve().parents[3]
LIVE_CLOSURE_PATHS = (
    "runtime/live_adapter.py",
    "core/game/__init__.py",
    "core/game/adapters.py",
    "core/game/arena.py",
    "core/game/canonical.py",
    "core/game/constants.py",
    "core/game/mechanics.py",
    "core/game/model.py",
    "core/game/policy.py",
)
SOURCE_PATHS = (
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
    *LIVE_CLOSURE_PATHS,
    "runtime/ml2_live_adapter.py",
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_bytes(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
    ).encode()


def catalog_mapping() -> dict:
    return {
        "schema_version": candidate_compiler.CATALOG_SCHEMA_VERSION,
        "catalog_id": "policy-runtime-test",
        "catalog_version": "policy-runtime-test.v1",
        "source_split": "train",
        "frozen": True,
        "templates": [],
    }


def fake_linux_elf_header() -> bytes:
    value = bytearray(128)
    value[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", value, 16, 3)  # ET_DYN
    struct.pack_into("<H", value, 18, 62)  # EM_X86_64
    value.extend(b"GLIBC_2.17\x00")
    return bytes(value)


def aligned(value: int, alignment: int) -> int:
    return (value + alignment - 1) & -alignment


def valid_linux_elf() -> bytes:
    """Build a small but structurally complete Linux RustNet ELF fixture."""

    dynamic_strings = bytearray(b"\0")

    def dynamic_string(value: str) -> int:
        offset = len(dynamic_strings)
        dynamic_strings.extend(value.encode("ascii") + b"\0")
        return offset

    symbol_name_offsets = {
        name: dynamic_string(name)
        for name in (
            "mlterm_rustnet_create",
            "mlterm_rustnet_pointer_value_forward",
            "mlterm_rustnet_destroy",
            "memcpy",
        )
    }
    provider_name_offset = dynamic_string("libc.so.6")
    glibc_name_offset = dynamic_string("GLIBC_2.17")

    section_names = bytearray(b"\0")

    def section_name(value: str) -> int:
        offset = len(section_names)
        section_names.extend(value.encode("ascii") + b"\0")
        return offset

    section_name_offsets = {
        name: section_name(name)
        for name in (
            ".dynstr",
            ".dynsym",
            ".gnu.version",
            ".gnu.version_r",
            ".dynamic",
            ".text",
            ".shstrtab",
        )
    }

    program_offset = 64
    program_count = 2
    cursor = aligned(program_offset + program_count * 56, 8)
    dynamic_string_offset = cursor
    cursor = aligned(cursor + len(dynamic_strings), 8)
    dynamic_symbol_offset = cursor
    dynamic_symbol_count = 5
    cursor = aligned(cursor + dynamic_symbol_count * 24, 2)
    version_symbol_offset = cursor
    cursor = aligned(cursor + dynamic_symbol_count * 2, 4)
    version_need_offset = cursor
    cursor = aligned(cursor + 32, 8)
    dynamic_offset = cursor
    dynamic_count = 8
    cursor = aligned(cursor + dynamic_count * 16, 16)
    text_offset = cursor
    text_size = 16
    cursor = aligned(cursor + text_size, 1)
    section_name_offset = cursor
    cursor = aligned(cursor + len(section_names), 8)
    section_offset = cursor
    section_count = 8
    raw = bytearray(section_offset + section_count * 64)

    identity = bytearray(16)
    identity[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into(
        "<16sHHIQQQIHHHHHH",
        raw,
        0,
        bytes(identity),
        3,
        62,
        1,
        0,
        program_offset,
        section_offset,
        0,
        64,
        56,
        program_count,
        64,
        section_count,
        7,
    )
    load_size = text_offset + text_size
    struct.pack_into(
        "<IIQQQQQQ",
        raw,
        program_offset,
        1,
        7,
        0,
        0,
        0,
        load_size,
        load_size,
        8,
    )
    struct.pack_into(
        "<IIQQQQQQ",
        raw,
        program_offset + 56,
        2,
        6,
        dynamic_offset,
        dynamic_offset,
        dynamic_offset,
        dynamic_count * 16,
        dynamic_count * 16,
        8,
    )

    raw[
        dynamic_string_offset : dynamic_string_offset + len(dynamic_strings)
    ] = dynamic_strings
    required_symbols = (
        "mlterm_rustnet_create",
        "mlterm_rustnet_pointer_value_forward",
        "mlterm_rustnet_destroy",
    )
    for index, name in enumerate(required_symbols, start=1):
        struct.pack_into(
            "<IBBHQQ",
            raw,
            dynamic_symbol_offset + index * 24,
            symbol_name_offsets[name],
            0x12,
            0,
            6,
            text_offset + index,
            1,
        )
    struct.pack_into(
        "<IBBHQQ",
        raw,
        dynamic_symbol_offset + 4 * 24,
        symbol_name_offsets["memcpy"],
        0x12,
        0,
        0,
        0,
        0,
    )
    struct.pack_into("<5H", raw, version_symbol_offset, 0, 1, 1, 1, 2)
    struct.pack_into(
        "<HHIII",
        raw,
        version_need_offset,
        1,
        1,
        provider_name_offset,
        16,
        0,
    )
    struct.pack_into(
        "<IHHII",
        raw,
        version_need_offset + 16,
        0,
        0,
        2,
        glibc_name_offset,
        0,
    )
    dynamic_entries = (
        (5, dynamic_string_offset),
        (6, dynamic_symbol_offset),
        (10, len(dynamic_strings)),
        (11, 24),
        (0x6FFFFFF0, version_symbol_offset),
        (0x6FFFFFFE, version_need_offset),
        (0x6FFFFFFF, 1),
        (0, 0),
    )
    for index, entry in enumerate(dynamic_entries):
        struct.pack_into("<qQ", raw, dynamic_offset + index * 16, *entry)
    raw[text_offset : text_offset + text_size] = b"\x90" * text_size
    raw[section_name_offset : section_name_offset + len(section_names)] = section_names

    sections = (
        (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        (
            section_name_offsets[".dynstr"],
            3,
            2,
            dynamic_string_offset,
            dynamic_string_offset,
            len(dynamic_strings),
            0,
            0,
            1,
            0,
        ),
        (
            section_name_offsets[".dynsym"],
            11,
            2,
            dynamic_symbol_offset,
            dynamic_symbol_offset,
            dynamic_symbol_count * 24,
            1,
            1,
            8,
            24,
        ),
        (
            section_name_offsets[".gnu.version"],
            0x6FFFFFFF,
            2,
            version_symbol_offset,
            version_symbol_offset,
            dynamic_symbol_count * 2,
            2,
            0,
            2,
            2,
        ),
        (
            section_name_offsets[".gnu.version_r"],
            0x6FFFFFFE,
            2,
            version_need_offset,
            version_need_offset,
            32,
            1,
            1,
            4,
            0,
        ),
        (
            section_name_offsets[".dynamic"],
            6,
            3,
            dynamic_offset,
            dynamic_offset,
            dynamic_count * 16,
            1,
            0,
            8,
            16,
        ),
        (
            section_name_offsets[".text"],
            1,
            6,
            text_offset,
            text_offset,
            text_size,
            0,
            0,
            16,
            0,
        ),
        (
            section_name_offsets[".shstrtab"],
            3,
            0,
            0,
            section_name_offset,
            len(section_names),
            0,
            0,
            1,
            0,
        ),
    )
    for index, section in enumerate(sections):
        struct.pack_into("<IIQQQQIIQQ", raw, section_offset + index * 64, *section)
    return bytes(raw)


def fixture_source(relative: str) -> Path:
    if relative.startswith(("core/", "runtime/")):
        return ROOT / "algos" / "hybrid_clean" / relative
    return ROOT / relative


class PackageFixture:
    def __init__(self, directory: str) -> None:
        self.root = Path(directory)
        runtime = self.root / "ml2_runtime"
        runtime.mkdir(parents=True)
        self.artifact = runtime / "model.rustnet.json"
        self.library = runtime / "libmlterm_rustnet_v2.so"
        self.catalog = runtime / "candidate_catalog.json"
        self.artifact.write_bytes(b'{"fake":"artifact"}\n')
        self.library.write_bytes(valid_linux_elf())
        self.catalog.write_bytes(canonical_bytes(catalog_mapping()))
        for relative in SOURCE_PATHS:
            source = fixture_source(relative)
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if relative == "tools/ml2/data/contract.py":
                target.write_text(
                    f"PUBLIC_STATE_VERSION = {PUBLIC_STATE_VERSION!r}\n"
                    '__all__ = ["PUBLIC_STATE_VERSION"]\n'
                )
            elif source.is_file():
                shutil.copyfile(source, target)
            else:
                target.write_text('"""ML2 deployment package marker."""\n')
        source_manifest = {
            relative: digest((self.root / relative).read_bytes())
            for relative in SOURCE_PATHS
        }
        parsed_catalog = candidate_compiler.CandidateCatalog.from_mapping(catalog_mapping())
        self.payload = {
            "schema_version": "hybrid_clean.ml2_deployment.v1",
            "deployment_status": {
                "live_behavior_switch": False,
                "submission_ready": False,
                "purpose": "opt_in_packaging_and_deploy_closure_validation_only",
            },
            "model": {
                "path": "ml2_runtime/model.rustnet.json",
                "sha256": digest(self.artifact.read_bytes()),
                "size_bytes": self.artifact.stat().st_size,
                "format": "test.rustnet.v2",
                "model_version": "test.model.v2",
            },
            "library": {
                "path": "ml2_runtime/libmlterm_rustnet_v2.so",
                "sha256": digest(self.library.read_bytes()),
                "size_bytes": self.library.stat().st_size,
                "platform": "linux-x86_64",
                "required_symbols": [
                    "mlterm_rustnet_create",
                    "mlterm_rustnet_pointer_value_forward",
                    "mlterm_rustnet_destroy",
                ],
                "maximum_glibc": "2.17",
                "allowed_maximum_glibc": "2.17",
            },
            "catalog": {
                "path": "ml2_runtime/candidate_catalog.json",
                "sha256": digest(self.catalog.read_bytes()),
                "content_sha256": parsed_catalog.sha256,
                "catalog_id": parsed_catalog.catalog_id,
                "catalog_version": parsed_catalog.catalog_version,
                "template_ids": [],
                "template_order_sha256": sha256_json([]),
            },
            "compiler": {
                "name": candidate_compiler.COMPILER_NAME,
                "version": candidate_compiler.COMPILER_VERSION,
                "base_grammar_version": candidate_compiler.BASE_GRAMMAR_VERSION,
                "support_schema_version": candidate_compiler.SUPPORT_SCHEMA_VERSION,
                "public_state_version": PUBLIC_STATE_VERSION,
                "candidate_order": candidate_compiler.ORDERING_VERSION,
                "cap": 64,
                "base_width": 12,
                "source_sha256": sha256_json(source_manifest),
                "source_manifest": source_manifest,
            },
            "runtime": {
                "wrapper": "tools/ml2/rustnet/ctypes_wrapper.py",
                "stdlib_only": True,
            },
            "archive_policy": {
                "size_relation": "strictly_less_than",
                "maximum_bytes": 50_000_000,
            },
        }
        self.sidecar = self.write_sidecar()

    def write_sidecar(self) -> Path:
        for old in (self.root / "ml2_runtime").glob("deployment.*.json"):
            old.unlink()
        raw = canonical_bytes(self.payload)
        sidecar = self.root / "ml2_runtime" / f"deployment.{digest(raw)}.json"
        sidecar.write_bytes(raw)
        self.sidecar = sidecar
        return sidecar

    def refresh_source(self, relative: str) -> None:
        manifest = self.payload["compiler"]["source_manifest"]
        manifest[relative] = digest((self.root / relative).read_bytes())
        self.payload["compiler"]["source_sha256"] = sha256_json(manifest)
        self.write_sidecar()


@dataclass
class FakeAction:
    action_hash: str


class FakeSupport:
    def __init__(self, count: int) -> None:
        self.cap = 64
        self.base_width = 12
        self.actor = 1
        self.mirror = False
        self.actions = tuple(FakeAction(digest(f"action-{i}".encode())) for i in range(count))
        self.state_context_sha256 = digest(b"state-context")
        self.catalog_sha256 = candidate_compiler.CandidateCatalog.from_mapping(
            catalog_mapping()
        ).sha256

    @property
    def hashes(self) -> tuple[str, ...]:
        return tuple(action.action_hash for action in self.actions)

    @property
    def order_sha256(self) -> str:
        return sha256_json(list(self.hashes))

    def action_tensors(self):
        planes = []
        for index in range(len(self.actions)):
            candidate = [
                [
                    [float(index * 1_000_000 + plane * 10_000 + y * 100 + x) for x in range(28)]
                    for y in range(28)
                ]
                for plane in range(8)
            ]
            planes.append(candidate)
        scalars = [[float(index)] * 8 for index in range(len(self.actions))]
        return planes, scalars, list(self.hashes)


class FakeBatch:
    def __init__(self, count: int) -> None:
        self.support = FakeSupport(count)
        self.canonical_state = {
            "tensor": [
                [
                    [float(plane * 10_000 + y * 100 + x) for x in range(28)]
                    for y in range(28)
                ]
                for plane in range(40)
            ],
            "scalars": [0.0] * 38,
        }

    def selection(self, index: int, *, deadline=None):
        del deadline
        return SimpleNamespace(index=index, action_hash=self.support.hashes[index])


class FakeAdapter:
    def __init__(self, count: int = 3) -> None:
        self.count = count
        self.prepare_calls = 0
        self.resolve_calls = 0
        self.batch: FakeBatch | None = None
        self.mutate_inputs = False

    def prepare_ml2_live_batch(self, state, history, actor, mirror, cfg, catalog, **kwargs):
        if self.mutate_inputs:
            state["adapter_mutation"] = True
            cfg["adapter_mutation"] = True
            history["adapter_mutation"] = True
        del state, history, cfg, catalog, kwargs
        self.prepare_calls += 1
        self.batch = FakeBatch(self.count)
        self.batch.support.actor = actor
        self.batch.support.mirror = mirror
        return self.batch

    def resolve_ml2_selection(self, batch, selection, *, deadline=None):
        del deadline
        self.resolve_calls += 1
        return ("hybrid", batch.support.hashes[selection.index])


class FakeWrapper:
    def __init__(self, selected_index: int = 0) -> None:
        self.selected_index = selected_index
        self.calls = 0
        self.inputs = None
        self.mutate = None
        self.override = {}

    def infer(self, **kwargs):
        self.calls += 1
        self.inputs = kwargs
        if self.mutate is not None:
            self.mutate()
        count = len(kwargs["candidate_scalars"]) // 8
        probabilities = tuple([1.0 / count] * count)
        values = {
            "wdl_logits": (0.0, 0.0, 0.0),
            "wdl_probabilities": (0.2, 0.5, 0.3),
            "value": 0.1,
            "pointer_logits": tuple([1.0] * count),
            "pointer_probabilities": probabilities,
            "selected_index": self.selected_index,
        }
        values.update(self.override)
        return SimpleNamespace(**values)


class SequenceClock:
    def __init__(self, values):
        self.values = iter(values)
        self.last = 0.0

    def __call__(self):
        self.last = next(self.values, self.last)
        return self.last


class MutableClock:
    def __init__(self, value=0.0):
        self.value = value

    def __call__(self):
        return self.value


class ML2PolicyRuntimeTests(unittest.TestCase):
    def make_runtime(self, fixture, *, count=3, selected=0, clock=None):
        adapter = FakeAdapter(count)
        wrapper = FakeWrapper(selected)
        runtime = ML2PolicyRuntime(
            package_root=fixture.root,
            adapter=adapter,
            wrapper=wrapper,
            clock=(lambda: 0.0) if clock is None else clock,
        )
        return runtime, adapter, wrapper

    def test_discovery_and_exact_asset_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            self.assertEqual(discover_ml2_sidecar(fixture.root), fixture.sidecar.resolve())
            runtime, _, _ = self.make_runtime(fixture)
            self.assertEqual(runtime.deployment.sidecar_path, fixture.sidecar.resolve())
            runtime.close()

            fixture.artifact.write_bytes(b"tampered")
            with self.assertRaisesRegex(ML2DeploymentError, "model (size|SHA-256)"):
                self.make_runtime(fixture)

    def test_explicit_sidecar_requires_and_verifies_external_pin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            adapter = FakeAdapter()
            wrapper = FakeWrapper()
            with self.assertRaisesRegex(ML2DeploymentError, "trusted source"):
                ML2PolicyRuntime(
                    sidecar_path=fixture.sidecar,
                    adapter=adapter,
                    wrapper=wrapper,
                )
            with self.assertRaisesRegex(ML2DeploymentError, "trusted expected"):
                ML2PolicyRuntime(
                    sidecar_path=fixture.sidecar,
                    expected_sidecar_sha256="0" * 64,
                    adapter=adapter,
                    wrapper=wrapper,
                )
            runtime = ML2PolicyRuntime(
                sidecar_path=fixture.sidecar,
                expected_sidecar_sha256=digest(fixture.sidecar.read_bytes()),
                adapter=adapter,
                wrapper=wrapper,
            )
            self.assertEqual(runtime.deployment.sidecar_sha256, digest(fixture.sidecar.read_bytes()))

    def test_sidecar_catalog_and_source_tampering_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            fixture.payload["deployment_status"]["live_behavior_switch"] = True
            fixture.write_sidecar()
            with self.assertRaisesRegex(ML2DeploymentError, "live_behavior_switch"):
                self.make_runtime(fixture)

            fixture.payload["deployment_status"]["live_behavior_switch"] = False
            fixture.payload["compiler"]["source_manifest"][SOURCE_PATHS[3]] = "0" * 64
            fixture.payload["compiler"]["source_sha256"] = sha256_json(
                fixture.payload["compiler"]["source_manifest"]
            )
            fixture.write_sidecar()
            with self.assertRaisesRegex(ML2DeploymentError, "source hash mismatch"):
                self.make_runtime(fixture)

    def test_full_live_source_closure_is_required_and_hash_pinned(self) -> None:
        for relative in LIVE_CLOSURE_PATHS:
            with self.subTest(relative=relative, failure="omission"):
                with tempfile.TemporaryDirectory() as temporary:
                    fixture = PackageFixture(temporary)
                    manifest = fixture.payload["compiler"]["source_manifest"]
                    manifest.pop(relative)
                    fixture.payload["compiler"]["source_sha256"] = sha256_json(manifest)
                    fixture.write_sidecar()
                    with self.assertRaisesRegex(ML2DeploymentError, "source manifest is missing"):
                        self.make_runtime(fixture)

            with self.subTest(relative=relative, failure="tamper"):
                with tempfile.TemporaryDirectory() as temporary:
                    fixture = PackageFixture(temporary)
                    source = fixture.root / relative
                    source.write_bytes(source.read_bytes() + b"\n# tampered\n")
                    with self.assertRaisesRegex(ML2DeploymentError, "source hash mismatch"):
                        self.make_runtime(fixture)

    def test_verified_module_origin_mismatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            adapter_path = fixture.root / "runtime/ml2_live_adapter.py"
            adapter_path.write_text(
                f"__file__ = {str(ROOT / 'algos/hybrid_clean/runtime/ml2_live_adapter.py')!r}\n"
            )
            fixture.refresh_source("runtime/ml2_live_adapter.py")
            with self.assertRaisesRegex(
                ML2DeploymentError, "escaped package_root|origin mismatch"
            ):
                self.make_runtime(fixture)

    def test_cap_order_and_compiler_version_are_pinned(self) -> None:
        cases = (
            (("compiler", "cap"), 63, "cap"),
            (("compiler", "base_width"), 11, "base width"),
            (("compiler", "candidate_order"), "wrong", "candidate_order"),
            (("compiler", "version"), "wrong", "version"),
            (("library", "platform"), "darwin-arm64", "linux-x86_64"),
        )
        for path, value, message in cases:
            with self.subTest(path=path), tempfile.TemporaryDirectory() as temporary:
                fixture = PackageFixture(temporary)
                fixture.payload[path[0]][path[1]] = value
                fixture.write_sidecar()
                with self.assertRaisesRegex(ML2DeploymentError, message):
                    self.make_runtime(fixture)

    def test_glibc_bound_and_elf_metadata_are_verified(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            fixture.payload["library"]["allowed_maximum_glibc"] = "2.16"
            fixture.write_sidecar()
            with self.assertRaisesRegex(ML2DeploymentError, "exceeds"):
                self.make_runtime(fixture)

        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            fixture.library.write_bytes(b"not-elf")
            fixture.payload["library"]["sha256"] = digest(fixture.library.read_bytes())
            fixture.payload["library"]["size_bytes"] = fixture.library.stat().st_size
            fixture.write_sidecar()
            with self.assertRaisesRegex(ML2DeploymentError, "ELF64"):
                self.make_runtime(fixture)

    def test_elf_parser_rejects_fake_headers_and_raw_glibc_strings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            library = Path(temporary) / "library.so"
            library.write_bytes(fake_linux_elf_header())
            with self.assertRaisesRegex(ML2DeploymentError, "identification|header|table"):
                _verify_linux_library(library, "2.17", "2.17")

            library.write_bytes(valid_linux_elf() + b"GLIBC_9.99\0")
            _verify_linux_library(library, "2.17", "9.99")
            with self.assertRaisesRegex(ML2DeploymentError, "differs"):
                _verify_linux_library(library, "9.99", "9.99")

    def test_elf_parser_rejects_truncation_overflow_overlap_and_missing_exports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            library = Path(temporary) / "library.so"
            valid = valid_linux_elf()

            library.write_bytes(valid[:-20])
            with self.assertRaisesRegex(ML2DeploymentError, "truncated"):
                _verify_linux_library(library, "2.17", "2.17")

            overflow = bytearray(valid)
            struct.pack_into("<Q", overflow, 40, (1 << 64) - 32)
            library.write_bytes(overflow)
            with self.assertRaisesRegex(ML2DeploymentError, "overflows"):
                _verify_linux_library(library, "2.17", "2.17")

            overlap = bytearray(valid)
            section_offset = struct.unpack_from("<Q", overlap, 40)[0]
            dynamic_symbol_offset = struct.unpack_from(
                "<Q", overlap, section_offset + 2 * 64 + 24
            )[0]
            struct.pack_into("<Q", overlap, section_offset + 64 + 24, dynamic_symbol_offset)
            library.write_bytes(overlap)
            with self.assertRaisesRegex(ML2DeploymentError, "overlap"):
                _verify_linux_library(library, "2.17", "2.17")

            missing_export = valid.replace(
                b"mlterm_rustnet_create\0", b"xlterm_rustnet_create\0", 1
            )
            library.write_bytes(missing_export)
            with self.assertRaisesRegex(ML2DeploymentError, "required exports"):
                _verify_linux_library(library, "2.17", "2.17")

    def test_real_linux_rustnet_fixture_is_parser_compatible(self) -> None:
        library = (
            ROOT
            / "results/hybrid_clean_training/linux_runtime/libmlterm_rustnet_v2.so"
        )
        if not library.is_file():
            self.skipTest("real Linux RustNet fixture is not present")
        _verify_linux_library(library, "2.34", "2.34")

    def test_deadline_is_checked_before_compile_and_before_infer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            runtime, adapter, wrapper = self.make_runtime(fixture, clock=lambda: 2.0)
            with self.assertRaises(ML2PolicyDeadlineExceeded):
                runtime.select({}, {}, 1, False, deadline=1.0)
            self.assertEqual(adapter.prepare_calls, 0)
            self.assertEqual(wrapper.calls, 0)

        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            clock = SequenceClock([0.0, 0.0, 0.0, 0.0, 0.0, 2.0])
            runtime, adapter, wrapper = self.make_runtime(fixture, clock=clock)
            with self.assertRaises(ML2PolicyDeadlineExceeded):
                runtime.select({}, {}, 1, False, deadline=1.0)
            self.assertEqual(adapter.prepare_calls, 1)
            self.assertEqual(wrapper.calls, 0)

    def test_native_call_is_not_preempted_but_late_result_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            clock = MutableClock()
            runtime, _, wrapper = self.make_runtime(fixture, clock=clock)
            wrapper.mutate = lambda: setattr(clock, "value", 2.0)
            with self.assertRaises(ML2PolicyDeadlineExceeded):
                runtime.select({}, {}, 1, False, deadline=1.0)
            self.assertEqual(wrapper.calls, 1)

    def test_variable_n_order_and_wrapper_tie_index_pass_through(self) -> None:
        for count, selected in ((1, 0), (3, 1), (7, 5)):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as temporary:
                fixture = PackageFixture(temporary)
                runtime, _, wrapper = self.make_runtime(
                    fixture, count=count, selected=selected
                )
                decision = runtime.select({}, {}, 1, False)
                self.assertEqual(decision.selected_index, selected)
                self.assertEqual(decision.action_hash, decision.candidate_hashes[selected])
                self.assertEqual(len(wrapper.inputs["state_planes"]), 40 * 28 * 28)
                self.assertEqual(len(wrapper.inputs["state_scalars"]), 38)
                self.assertEqual(len(wrapper.inputs["candidate_planes"]), count * 8 * 28 * 28)
                self.assertEqual(len(wrapper.inputs["candidate_scalars"]), count * 8)
                offset = 8 * 28 * 28
                self.assertEqual(
                    [
                        wrapper.inputs["state_planes"][0],
                        wrapper.inputs["state_planes"][1],
                        wrapper.inputs["state_planes"][28],
                        wrapper.inputs["state_planes"][28 * 28],
                    ],
                    [0.0, 1.0, 100.0, 10_000.0],
                )
                self.assertEqual(
                    [wrapper.inputs["candidate_planes"][i * offset] for i in range(count)],
                    [float(i * 1_000_000) for i in range(count)],
                )
                self.assertEqual(
                    [
                        wrapper.inputs["candidate_planes"][1],
                        wrapper.inputs["candidate_planes"][28],
                        wrapper.inputs["candidate_planes"][28 * 28],
                    ],
                    [1.0, 100.0, 10_000.0],
                )

    def test_real_live_adapter_contract_with_injected_wrapper(self) -> None:
        from algos.hybrid_clean.runtime.test_ml2_live_adapter import config

        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            wrapper = FakeWrapper(selected_index=0)
            runtime = ML2PolicyRuntime(
                package_root=fixture.root,
                wrapper=wrapper,
                clock=lambda: 0.0,
            )
            self.assertEqual(
                Path(runtime._adapter.__file__).resolve(),
                (fixture.root / "runtime/ml2_live_adapter.py").resolve(),
            )
            state = {
                "schema_version": PUBLIC_STATE_VERSION,
                "turn": 7,
                "players": {
                    1: {"hp": 30, "sp": 40, "mp": 20},
                    2: {"hp": 30, "sp": 40, "mp": 20},
                },
                "structures": [],
                "mobiles": [],
            }
            decision = runtime.select(state, config(), 1, False, {})
            self.assertEqual(decision.selected_index, 0)
            self.assertEqual(decision.ml2_action.action_hash, decision.action_hash)
            self.assertEqual(len(wrapper.inputs["state_planes"]), 40 * 28 * 28)
            self.assertGreaterEqual(len(decision.candidate_hashes), 1)

    def test_invalid_outputs_and_selected_hash_change_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            runtime, adapter, wrapper = self.make_runtime(fixture)
            wrapper.override["value"] = float("nan")
            with self.assertRaisesRegex(ML2PolicyRuntimeError, "not finite"):
                runtime.select({}, {}, 1, False)

            wrapper.override = {"selected_index": 99}
            with self.assertRaisesRegex(ML2PolicyRuntimeError, "outside support"):
                runtime.select({}, {}, 1, False)

            wrapper.override = {}
            wrapper.mutate = lambda: setattr(
                adapter.batch.support.actions[0], "action_hash", digest(b"changed")
            )
            with self.assertRaisesRegex(ML2PolicyRuntimeError, "hashes changed"):
                runtime.select({}, {}, 1, False)

    def test_repeated_call_is_deterministic_and_inputs_are_not_mutated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            runtime, adapter, _ = self.make_runtime(fixture, selected=2)
            state = {"turn": 4, "nested": [1, 2]}
            cfg = {"resources": {"maxBits": 150}}
            history = {"breaches": {1: []}}
            before = copy.deepcopy([state, cfg, history])
            adapter.mutate_inputs = True
            first = runtime.select(state, cfg, 1, False, history)
            second = runtime.select(state, cfg, 1, False, history)
            self.assertEqual(first, second)
            self.assertEqual([state, cfg, history], before)
            self.assertEqual(first.hybrid_action, ("hybrid", first.action_hash))

    def test_concurrent_calls_are_serialized_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = PackageFixture(temporary)
            runtime, adapter, wrapper = self.make_runtime(fixture, count=1)
            with ThreadPoolExecutor(max_workers=4) as executor:
                decisions = tuple(
                    executor.map(lambda _: runtime.select({}, {}, 1, False), range(8))
                )
            self.assertTrue(all(decision == decisions[0] for decision in decisions))
            self.assertEqual(adapter.prepare_calls, 8)
            self.assertEqual(wrapper.calls, 8)

    def test_repository_and_flat_runtime_imports(self) -> None:
        repository = importlib.import_module(
            "algos.hybrid_clean.runtime.ml2_policy_runtime"
        )
        self.assertIs(repository.ML2PolicyRuntime, ML2PolicyRuntime)
        flat_root = str(ROOT / "algos" / "hybrid_clean")
        modules_before = set(sys.modules)
        sys.path.insert(0, flat_root)
        try:
            flat = importlib.import_module("runtime.ml2_policy_runtime")
            self.assertEqual(flat.ML2PolicyRuntime.__name__, "ML2PolicyRuntime")
        finally:
            sys.path.remove(flat_root)
            for name in set(sys.modules).difference(modules_before):
                if name == "runtime" or name.startswith("runtime."):
                    sys.modules.pop(name, None)


if __name__ == "__main__":
    unittest.main()
