"""
Generate JSON-LD contexts
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import click
from jsonasobj2 import JsonObj, as_json
from rdflib import SKOS, XSD, Namespace
from rdflib.plugins.shared.jsonld.context import Context as JsonLdContext

from linkml._version import __version__
from linkml.generators.common.prefixes import (
    added_preferred_prefixes,
    normalize_prefixes_option,
    preferred_prefixes,
    standardize_prefix,
    standardize_values,
)
from linkml.utils.deprecation import XSD_ANYURI_AS_IRI_OPTION, deprecated_fields, deprecation_warning
from linkml.utils.generator import Generator, shared_arguments
from linkml_runtime.linkml_model.meta import ClassDefinition, EnumDefinition, SlotDefinition
from linkml_runtime.utils.formatutils import camelcase, underscore
from linkml_runtime.utils.rdf_terms import type_term
from linkml_runtime.utils.schemaview import SchemaView

ENUM_CONTEXT = {
    "text": "skos:notation",
    "description": "skos:prefLabel",
    "meaning": "@id",
}

# The form of a JSON-LD keyword, the ABNF rule "@"1*ALPHA (JSON-LD 1.1 API §4.2.2)
KEYWORD_FORM = re.compile(r"@[A-Za-z]+")


@deprecated_fields({"emit_metadata": "metadata"})
@dataclass
class ContextGenerator(Generator):
    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.1.1"
    valid_formats = ["context", "json"]
    visit_all_class_slots = False
    uses_schemaloader = True
    requires_metamodel = True
    file_extension = "context.jsonld"

    # ObjectVars
    emit_prefixes: set[str] = field(default_factory=lambda: set())
    default_ns: str = None
    context_body: dict = field(default_factory=lambda: dict())
    slot_class_maps: dict = field(default_factory=lambda: dict())
    metadata: bool = False
    model: bool | None = True
    base: str | Namespace | None = None
    output: str | None = None
    prefixes: bool | None = True
    flatprefixes: bool | None = False
    fix_multivalue_containers: bool | None = False
    normalize_prefixes: bool = False
    """Also define the conventional prefix names of :mod:`linkml.generators.common.prefixes`,
    e.g. ``dc`` where the schema declares ``dce``, and write compact IRIs with them."""
    exclude_imports: bool = False
    """If True, elements from imported schemas won't be included in the generated context"""
    exclude_external_imports: bool = False
    """If True, elements from URL-based external vocabulary imports are excluded.

    Local file imports and linkml standard imports are kept.  This is useful
    when extending an external ontology (e.g. W3C Verifiable Credentials)
    whose terms are ``@protected`` in their own JSON-LD context — redefining
    them locally would violate JSON-LD 1.1 §4.1.11.

    This flag is effective regardless of the ``mergeimports`` setting:
    even with ``mergeimports=False``, external vocabulary elements can
    leak into the context via the schema map.
    """
    _local_classes: set | None = field(default=None, repr=False)
    _local_slots: set | None = field(default=None, repr=False)
    _external_classes: set | None = field(default=None, repr=False)
    _external_slots: set | None = field(default=None, repr=False)
    _enum_coercions: dict[str, dict] = field(default_factory=dict, repr=False)
    use_curies: bool = False
    """If true, use class_uri/slot_uri CURIEs as class and non-identifier slot
    context keys. Identifier slots retain their slot-name key and map to ``@id``.
    """

    xsd_anyuri_as_iri: bool | None = None
    """Deprecated and without effect: values of ``uri``, ``uriorcurie`` and the types
    derived from them are always coerced to ``@id``."""

    # Framing (opt-in via CLI flag)
    emit_frame: bool = False
    embed_context_in_frame: bool = False
    frame_body: dict = field(default_factory=lambda: dict())
    frame_root: str | None = None

    def __post_init__(self) -> None:
        if self.xsd_anyuri_as_iri is not None:
            deprecation_warning(XSD_ANYURI_AS_IRI_OPTION, stack_level=4)
        super().__post_init__()
        if self.namespaces is None:
            raise TypeError("Schema text must be supplied to context generator.  Preparsed schema will not work")
        if self.exclude_imports or self.exclude_external_imports:
            if self.schemaview:
                sv = self.schemaview
            else:
                source = self.schema.source_file or self.schema
                if isinstance(source, str) and self.base_dir and not Path(source).is_absolute():
                    source = str(Path(self.base_dir) / source)
                sv = SchemaView(source, importmap=self.importmap, base_dir=self.base_dir)
            if self.exclude_imports:
                self._local_classes = set(sv.all_classes(imports=False).keys())
                self._local_slots = set(sv.all_slots(imports=False).keys())
            if self.exclude_external_imports:
                self._external_classes, self._external_slots = self._collect_external_elements(sv)

    @staticmethod
    def _collect_external_elements(sv: SchemaView) -> tuple[set[str], set[str]]:
        """Identify classes and slots from URL-based external vocabulary imports.

        Walks the SchemaView ``schema_map`` (populated by ``imports_closure``)
        and collects element names from schemas whose import key starts with
        ``http://`` or ``https://``.  Local file imports and ``linkml:``
        standard imports are left untouched.
        """
        sv.imports_closure()
        external_classes: set[str] = set()
        external_slots: set[str] = set()
        for schema_key, schema_def in sv.schema_map.items():
            if schema_key == sv.schema.name:
                continue
            if schema_key.startswith("http://") or schema_key.startswith("https://"):
                external_classes.update(schema_def.classes.keys())
                external_slots.update(schema_def.slots.keys())
        return external_classes, external_slots

    def visit_schema(self, base: str | Namespace | None = None, output: str | None = None, **_):
        # Whether a class or slot definition carries a scoped context, a JSON-LD 1.1 construct
        self._uses_scoped_contexts = False
        # Add any explicitly declared prefixes
        for prefix in self.schema.prefixes.values():
            self.emit_prefixes.add(prefix.prefix_prefix)

        # Add any prefixes explicitly declared
        for pfx in self.schema.emit_prefixes:
            self.add_prefix(pfx)

        # Add the default prefix
        if self.schema.default_prefix:
            dflt = self.namespaces.prefix_for(self.schema.default_prefix)
            if dflt:
                self.default_ns = dflt
            if self.default_ns:
                default_uri = self.namespaces[self.default_ns]
                self.emit_prefixes.add(self.default_ns)
            else:
                default_uri = self.schema.default_prefix
                if self.schema.name:
                    self.namespaces[self.schema.name] = default_uri
                    self.emit_prefixes.add(self.schema.name)
            self.context_body["@vocab"] = default_uri

    def end_schema(
        self,
        base: str | Namespace | None = None,
        output: str | None = None,
        prefixes: bool | None = None,
        flatprefixes: bool | None = None,
        model: bool | None = None,
        **_,
    ) -> str:
        if base is None:
            base = self.base
        if output is None:
            output = self.output
        if prefixes is None:
            prefixes = self.prefixes
        if flatprefixes is None:
            flatprefixes = self.flatprefixes
        if model is None:
            model = self.model

        context = JsonObj()
        if self.metadata:
            comments = JsonObj()
            comments.description = "Auto generated by LinkML jsonld context generator"
            if self.schema.generation_date:
                comments.generation_date = self.schema.generation_date
            comments.source = self.schema.source_file
            context.comments = comments
        context_content = {"xsd": "http://www.w3.org/2001/XMLSchema#"}
        uses_prefix_flag = False
        if base:
            base = str(base)
            if "://" not in base:
                self.context_body["@base"] = os.path.relpath(base, os.path.dirname(self.schema.source_file))
            else:
                self.context_body["@base"] = base
        preferred = None
        if self.normalize_prefixes and prefixes:
            preferred = added_preferred_prefixes(
                preferred_prefixes(self.prefix_schemaview()),
                {prefix: str(self.namespaces[prefix]) for prefix in self.emit_prefixes},
                terms=self.context_body.keys() | self.slot_class_maps.keys(),
            )
        if prefixes:
            urls = {prefix: str(self.namespaces[prefix]) for prefix in self.emit_prefixes}
            if preferred is not None:
                urls |= {record.prefix: record.uri_prefix for record in preferred.records}
            for prefix in sorted(urls):
                url = urls[prefix]
                # Derived from line # ~5223 in pyld/lib/jsonld.py
                if bool(re.match(r".*[:/\?#\[\]@]$", url)) or flatprefixes:
                    context_content[prefix] = url
                else:
                    prefix_obj = JsonObj()
                    prefix_obj["@id"] = url
                    prefix_obj["@prefix"] = True
                    uses_prefix_flag = True
                    context_content[prefix] = prefix_obj
        if model:
            for k, v in self.context_body.items():
                context_content[k] = v
            for k, v in self.slot_class_maps.items():
                context_content[k] = v
        if preferred is not None:
            context_content = standardize_values(json.loads(as_json(context_content)), preferred)
        if uses_prefix_flag or (model and self._uses_scoped_contexts):
            # The context uses a JSON-LD 1.1 construct (``@prefix``, a scoped context), which a
            # JSON-LD 1.0 processor silently ignores. ``"@version": 1.1`` makes such a processor
            # stop instead (JSON-LD 1.1 §1.7), and a JSON-LD 1.1 processor then requires 1.1
            # processing (JSON-LD 1.1 API §4.1.2, step 5.5). A context without such a
            # construct stays loadable by a 1.0 processor.
            context_content = {"@version": 1.1, **context_content}
        context["@context"] = context_content
        if output and not self.embed_context_in_frame:
            with open(output, "w", encoding="UTF-8") as outf:
                outf.write(as_json(context))

        if self.emit_frame and self.frame_body and output:
            root_name = None
            for cname, c in self.schema.classes.items():
                if getattr(c, "tree_root", False):
                    root_name = cname
                    break
            if root_name is None and self.schema.classes:
                root_name = next(iter(self.schema.classes))

            if self.embed_context_in_frame:
                frame = {
                    "@context": context["@context"],
                    "@omitGraph": True,
                }
            else:
                frame = {
                    "@context": Path(output).name,
                    "@omitGraph": True,
                }
            if root_name:
                root_cls = self.schema.classes[root_name]
                frame["@type"] = root_cls.class_uri or root_cls.name
                if preferred is not None:
                    frame["@type"] = standardize_prefix(frame["@type"], preferred)

            for prop, rule in self.frame_body.items():
                frame[prop] = rule

            frame_path = Path(output).with_suffix(".frame.jsonld")
            with open(frame_path, "w", encoding="UTF-8") as f:
                json.dump(frame, f, indent=2, ensure_ascii=False)

        return str(as_json(context)) + "\n"

    def _curie(self, element: ClassDefinition | SlotDefinition) -> str:
        if self.schemaview is None:
            source = self.schema.source_file or self.schema
            if isinstance(source, str) and self.base_dir and not Path(source).is_absolute():
                source = str(Path(self.base_dir) / source)
            sv = SchemaView(source, importmap=self.importmap, base_dir=self.base_dir)
        else:
            sv = self.schemaview
        return sv.get_curie(element)

    def visit_class(self, cls: ClassDefinition) -> bool:
        if self.exclude_imports and cls.name not in self._local_classes:
            return False
        if self.exclude_external_imports and cls.name in self._external_classes:
            return False

        class_def = {}
        if self.use_curies:
            cn = self._curie(cls)
        else:
            cn = camelcase(cls.name)
        self.add_mappings(cls)

        self._build_element_id(class_def, cls.class_uri)

        # Build scoped context for slots whose range differs from the global definition.
        # This handles attributes and slot_usage overrides that change a slot's range
        # within a specific class (see: JSON-LD Scoped Contexts).
        scoped_context = self._build_scoped_context(cls)
        if scoped_context:
            class_def["@context"] = scoped_context
            self._uses_scoped_contexts = True

        if class_def:
            self.slot_class_maps[cn] = class_def

        # prefer explicit tree_root for frame @type
        if getattr(cls, "tree_root", False):
            self.frame_root = cls.name

        return True

    def _literal_coercion_for_ranges(self, ranges: list[str]) -> tuple[bool, str | None]:
        """Return an unambiguous JSON-LD coercion for LinkML type ranges.

        The returned tuple is ``(resolved, coercion)``:

        - ``resolved`` is ``True`` only when all LinkML type branches collapse
          to the same JSON-LD coercion.
        - ``coercion`` is the JSON-LD ``@type`` value, or ``None`` when the
          resolved result is "no coercion" (for example ``xsd:string``).

        This allows callers to distinguish between "resolved to no coercion"
        and "could not resolve safely because the branches disagree".
        """
        coercions: set[str | None] = set()
        for range_name in ranges:
            if range_name in self.schema.types:
                coercions.add(self._type_coercion(range_name))

        if not coercions:
            return False, None
        if len(coercions) == 1:
            return True, next(iter(coercions))
        return False, None

    def visit_slot(self, aliased_slot_name: str, slot: SlotDefinition) -> None:
        if self.exclude_imports and slot.name not in self._local_slots:
            return
        if self.exclude_external_imports and slot.name in self._external_slots:
            return

        if slot.identifier:
            slot_def = "@id"
        else:
            slot_def = {}
            if not slot.usage_slot_name:
                any_of_ranges = [any_of_el.range for any_of_el in slot.any_of]
                has_class_range = slot.range in self.schema.classes or any(
                    rng in self.schema.classes for rng in any_of_ranges
                )
                has_literal_range = any(rng in self.schema.types for rng in any_of_ranges)

                if has_class_range and has_literal_range:
                    # Mixed any_of: prefer literal coercion when unambiguous.
                    resolved, literal_coercion = self._literal_coercion_for_ranges(any_of_ranges)
                    if resolved and literal_coercion is not None:
                        slot_def["@type"] = literal_coercion
                elif has_class_range:
                    slot_def["@type"] = "@id"
                elif slot.range in self.schema.enums:
                    slot_def.update(self._enum_coercion(self.schema.enums[slot.range]))
                    self._uses_scoped_contexts = True
                    self._emit_skos_prefix()
                else:
                    coercion = self._type_coercion(slot.range)
                    if coercion is not None:
                        slot_def["@type"] = coercion

                if self.fix_multivalue_containers and slot.multivalued:
                    if slot.inlined and not slot.inlined_as_list:
                        slot_def["@container"] = "@index"
                    else:
                        slot_def["@container"] = "@set"

                self._build_element_id(slot_def, slot.slot_uri)
                self.add_mappings(slot)
        if slot_def:
            if slot.identifier:
                # Identifier slots map to the JSON-LD @id keyword. The context key
                # must be the slot *name* (the term used in instance data), not a
                # CURIE — even when --use-curies is enabled.
                key = underscore(aliased_slot_name)
            elif self.use_curies:
                key = self._curie(slot)
            else:
                key = underscore(aliased_slot_name)
            self.context_body[key] = slot_def

            # collect @embed only for object-valued slots (range is a class)
            if slot.range in self.schema.classes and slot.inlined is not None:
                self.frame_body[key] = {"@embed": "@always" if bool(slot.inlined) else "@never"}

    def _enum_coercion(self, enum: EnumDefinition) -> dict:
        """Return the term definition entries that coerce values of the enum *enum*.

        When every permissible value has a ``meaning``, the entries coerce a value to
        the meaning's IRI, the RDF term that ``rdflib_dumper`` and gen-shacl's ``sh:in``
        use: ``@type: @vocab`` IRI-expands a string value with the vocab flag set, which
        returns the IRI mapping of the term with that name (JSON-LD 1.1 API §5.3.2,
        step 2, and §5.2.2, step 4), and the scoped context defines one term per value.
        Any other enum only gets the SKOS mappings of :data:`ENUM_CONTEXT` for structured
        ``{text, description, meaning}`` values, so its values load as literals.

        The result is computed once per enum, so its warnings are logged once. A caller
        that emits the entries emits the ``skos`` prefix with :meth:`_emit_skos_prefix`.
        """
        if enum.name not in self._enum_coercions:
            self._enum_coercions[enum.name] = self._build_enum_coercion(enum)
        return self._enum_coercions[enum.name]

    def _build_enum_coercion(self, enum: EnumDefinition) -> dict:
        """Build the entries that :meth:`_enum_coercion` returns, logging what they cannot express."""
        values = enum.permissible_values
        without_meaning = [text for text, pv in values.items() if not pv or not pv.meaning]
        if not values or without_meaning:
            if len(without_meaning) < len(values):
                self.logger.warning(
                    "Enum %s: values without a meaning (%s) leave the enum without @vocab coercion in the "
                    "JSON-LD context, so its values with a meaning load as literals, unlike their IRIs in "
                    "rdflib_dumper output and in gen-shacl sh:in.",
                    enum.name,
                    ", ".join(without_meaning),
                )
            return {"@context": ENUM_CONTEXT}

        view = self.type_schemaview()
        scoped = dict(ENUM_CONTEXT)
        terms: dict[str, str] = {}
        for text, pv in values.items():
            meaning = view.expand_curie(pv.meaning)
            if text in scoped:
                del scoped[text]
                self.logger.warning(
                    "Enum %s: value '%s' replaces the '%s' key of structured enum values in the JSON-LD context.",
                    enum.name,
                    text,
                    text,
                )
            if not text or KEYWORD_FORM.fullmatch(text):
                # JSON-LD 1.1 API §4.2.2: an empty term is an invalid term definition and a
                # term of the form of a keyword is ignored.
                self.logger.warning(
                    "Enum %s: value '%s' cannot be a JSON-LD term, so it does not load as %s.",
                    enum.name,
                    text,
                    meaning,
                )
            elif "/" in text or ":" in text[1:-1]:
                # JSON-LD 1.1 API §4.2.2: such a term must IRI-expand to its own IRI mapping,
                # so the term is never needed: the value expands to its meaning without it or
                # cannot have that meaning at all.
                expanded = self._expand_iri(text)
                if expanded != meaning:
                    self.logger.warning(
                        "Enum %s: value '%s' expands to %s through the JSON-LD context, not to its meaning %s.",
                        enum.name,
                        text,
                        expanded,
                        meaning,
                    )
            else:
                terms[text] = meaning
        return {"@type": "@vocab", "@context": {**scoped, **terms}}

    def _expand_iri(self, value: str) -> str | None:
        """IRI-expand *value* with the vocab flag, as a value under ``@type: @vocab`` is.

        The expansion (JSON-LD 1.1 API §5.2.2) uses the schema's prefixes and default
        vocabulary, which the generated context declares.
        """
        context = {prefix: {"@id": str(self.namespaces[prefix]), "@prefix": True} for prefix in self.emit_prefixes}
        if "@vocab" in self.context_body:
            context["@vocab"] = self.context_body["@vocab"]
        return JsonLdContext(context).expand(value)

    def _emit_skos_prefix(self) -> None:
        """Emit the prefix that the SKOS mappings of an enum's scoped context use."""
        skos = self.namespaces.prefix_for(SKOS)
        if not skos:
            self.namespaces["skos"] = SKOS
            skos = "skos"
        self.emit_prefixes.add(skos)

    def _range_coercion(self, range_name: str) -> dict:
        """Return the term definition entries that coerce values of the range *range_name*.

        These are the entries :meth:`visit_slot` gives a slot with that range: ``@type``
        for a class or a coerced type, the enum's coercion for an enum, and nothing for
        a plain string.
        """
        if range_name in self.schema.classes:
            return {"@type": "@id"}
        if range_name in self.schema.enums:
            return self._enum_coercion(self.schema.enums[range_name])
        if range_name in self.schema.types:
            coercion = self._type_coercion(range_name)
            if coercion is not None:
                return {"@type": coercion}
        return {}

    def _type_coercion(self, type_name: str) -> str | None:
        """Return the JSON-LD ``@type`` coercion of values of the type *type_name*.

        Values of node types (:func:`~linkml_runtime.utils.rdf_terms.type_term`) are
        coerced to ``@id``, which also turns ``_:`` labels into blank nodes. Literals
        are coerced to their datatype as the schema writes it; plain strings need no
        coercion, so the result is ``None``.
        """
        view = self.type_schemaview()
        term = type_term(view, type_name)
        if term.kind.is_node:
            return "@id"
        if term.datatype is None or term.datatype == str(XSD.string):
            return None
        return view.induced_type(type_name).uri

    def _build_scoped_context(self, cls: ClassDefinition) -> dict:
        """Build a scoped JSON-LD context for class-level slot range overrides.

        When a class overrides a slot's range (via attributes or slot_usage),
        the global context entry won't coerce its values right. This method
        detects those overrides and returns context entries only when the
        override's coercion differs from the global definition. A scoped term
        replaces the global one (JSON-LD 1.1 §4.1.8), so it states the override's
        coercion in full: its ``@type`` and, for an enum, the enum's scoped context.
        """
        scoped: dict = {}

        def _add_if_type_differs(slot_name: str, override_range: str) -> None:
            """Add a scoped entry if the override's coercion differs from the global slot's."""
            global_slot = self.schema.slots[slot_name]
            global_coercion = self._range_coercion(global_slot.range) if global_slot.range else {}
            override_coercion = self._range_coercion(override_range)
            if override_coercion == global_coercion:
                return
            entry: dict = {}
            self._build_element_id(entry, global_slot.slot_uri)
            entry.update(override_coercion)
            if "@context" in override_coercion:
                self._emit_skos_prefix()
            if self.use_curies and not global_slot.identifier:
                scoped[self._curie(global_slot)] = entry
            else:
                scoped[underscore(slot_name)] = entry

        # Check attributes that shadow global slots
        for attr_name, attr in cls.attributes.items():
            if attr.range and attr_name in self.schema.slots:
                _add_if_type_differs(attr_name, attr.range)

        # Check slot_usage overrides
        for usage_name, usage in cls.slot_usage.items():
            if usage.range and usage_name in self.schema.slots:
                _add_if_type_differs(usage_name, usage.range)

        return scoped

    def _build_element_id(self, definition: Any, uri: str) -> None:
        """
        Defines the elements @id attribute according to the default namespace prefix of the schema.

        The @id namespace prefix is added only if it doesn't correspond to the default schema namespace prefix
        whether it is in URI format or as an alias.

        @param definition: the element (class or slot) definition
        @param uri: the uri of the element (class or slot)
        @return: None
        """
        uri_prefix, uri_suffix = self.namespaces.prefix_suffix(uri)
        is_default_namespace = uri_prefix == self.context_body["@vocab"] or uri_prefix == self.namespaces.prefix_for(
            self.context_body["@vocab"]
        )

        if not uri_prefix and not uri_suffix:
            definition["@id"] = uri
        elif not uri_prefix or is_default_namespace:
            definition["@id"] = uri_suffix
        else:
            definition["@id"] = (uri_prefix + ":" + uri_suffix) if uri_prefix else uri

        if uri_prefix and not is_default_namespace:
            self.add_prefix(uri_prefix)

    def serialize(
        self,
        base: str | Namespace | None = None,
        output: str | None = None,
        prefixes: bool | None = None,
        flatprefixes: bool | None = None,
        model: bool | None = None,
        **kwargs,
    ) -> str:
        return super().serialize(
            base=base, output=output, prefixes=prefixes, flatprefixes=flatprefixes, model=model, **kwargs
        )


@shared_arguments(ContextGenerator)
@click.command(name="jsonld-context")
@click.option("--base", help="Base URI for model")
@click.option(
    "--prefixes/--no-prefixes",
    default=True,
    show_default=True,
    help="Emit context for prefixes (default=--prefixes)",
)
@click.option(
    "--model/--no-model",
    default=True,
    show_default=True,
    help="Emit context for model elements (default=--model)",
)
@click.option(
    "--flatprefixes/--no-flatprefixes",
    default=False,
    show_default=True,
    help="Emit non-JSON-LD compliant prefixes as an object (deprecated: use gen-prefix-map instead).",
)
@click.option(
    "--emit-frame/--no-emit-frame",
    default=False,
    show_default=True,
    help="Also emit a <schema>.frame.jsonld file with @embed rules for framing",
)
@click.option(
    "--embed-context-in-frame/--no-embed-context-in-frame",
    default=False,
    show_default=True,
    help="Emit a <schema>.frame.jsonld file with @context embedded directly (single file)",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(),
    help="Output file name",
)
@click.option(
    "--fix-multivalue-containers/--no-fix-multivalue-containers",
    default=False,
    show_default=True,
    help="For multivalued attributes declare a fix container type ('@set' for lists, '@index' for dictionaries).",
)
@click.option(
    "--exclude-imports/--include-imports",
    default=False,
    show_default=True,
    help="Use --exclude-imports to exclude imported elements from the generated JSON-LD context. This is useful when "
    "extending an ontology whose terms already have context definitions in their own JSON-LD context file.",
)
@click.option(
    "--exclude-external-imports/--no-exclude-external-imports",
    default=False,
    show_default=True,
    help="Exclude elements from URL-based external vocabulary imports while keeping local file imports. "
    "Useful when extending ontologies (e.g. W3C VC v2) whose terms are @protected in their own JSON-LD context.",
)
@click.option(
    "--xsd-anyuri-as-iri/--no-xsd-anyuri-as-iri",
    default=None,
    help="Deprecated and without effect: values of uri, uriorcurie and the types derived from them are always IRIs.",
)
@click.option(
    "--use-curies/--not-use-curies",
    default=False,
    show_default=True,
    help="Use class_uri/slot_uri CURIEs as class and non-identifier slot context keys; identifier slots retain their "
    + "slot-name key and map to @id.",
)
@normalize_prefixes_option
@click.version_option(__version__, "-V", "--version")
def cli(yamlfile, emit_frame, embed_context_in_frame, output, **args):
    """Generate jsonld @context definition from LinkML model"""
    if (emit_frame or embed_context_in_frame) and not output:
        raise click.UsageError("--emit-frame/--embed-context-in-frame requires --output")
    gen = ContextGenerator(yamlfile, **args)
    if embed_context_in_frame:
        gen.emit_frame = True
        gen.embed_context_in_frame = True
    else:
        gen.emit_frame = emit_frame
    print(gen.serialize(output=output, **args))


if __name__ == "__main__":
    cli()
