JSON-LD Contexts
================

.. note ::
    When run with ``--emit-frame``, the generator writes a ``.frame.jsonld`` with ``@embed`` directives
    derived from slot ``inlined`` settings (``@always`` / ``@never``).

    Example::

        gen-jsonld-context schema.yaml --output schema.context.jsonld --emit-frame

    This produces two files:

    * ``schema.context.jsonld`` – the JSON-LD context
    * ``schema.frame.jsonld`` – the JSON-LD frame (only if @embed rules are present)

    Alternatively, you can embed the context directly into the frame and produce a single file::

        gen-jsonld-context schema.yaml --output schema.jsonld --embed-context-in-frame

    This produces one file:

    * ``schema.frame.jsonld`` – the JSON-LD frame with the full ``@context`` embedded

    ``--emit-frame`` and ``--embed-context-in-frame`` require ``--output``.

.. warning ::

    The JSON-LD context generator does not yet include ``@type``
    directives except at the top level.

Overview
--------

`JSON-LD context <https://www.w3.org/TR/json-ld/#the-context>`__
provides mapping from JSON to RDF.

.. code:: bash

   gen-jsonld-context personinfo.yaml > personinfo.context.jsonld

You can control the output via
`prefixes <https://linkml.io/linkml-model/latest/docs/prefixes/>`__
declarations and
`default_curi_maps <https://linkml.io/linkml-model/latest/docs/default_curi_maps/>`__.

Any JSON that conforms to the derived JSON Schema (see above) can be
converted to RDF using this context.

Values of ``uri``, ``uriorcurie``, the types derived from them, and the node
types ``objectidentifier`` and ``nodeidentifier`` are coerced to ``@id``; a type
derived from ``string`` with ``uri: xsd:anyURI`` keeps URI references as
``xsd:anyURI`` literals (see
:ref:`links-and-uri-references`).

Enum values
^^^^^^^^^^^

When every permissible value of an enum has a ``meaning``, a slot with that enum
as its range gets ``"@type": "@vocab"`` and a scoped context with one term per
value. A value then loads as its meaning's IRI, the same RDF term that
``rdflib_dumper`` writes and that gen-shacl lists in ``sh:in``. For this enum
(``ex`` is ``https://example.org/``):

.. code:: yaml

    enums:
      Color:
        permissible_values:
          red: {meaning: ex:Red}
          big red: {meaning: other:BigRed}

a slot ``color`` with the range ``Color`` gets this entry:

.. code:: json

    "color": {
      "@type": "@vocab",
      "@context": {
        "text": "skos:notation",
        "description": "skos:prefLabel",
        "meaning": "@id",
        "red": "https://example.org/Red",
        "big red": "https://example.org/other/BigRed"
      },
      "@id": "color"
    }

``@type: @vocab`` IRI-expands a string value with the vocab flag set, and that
expansion returns the IRI mapping of the term with the value's name
(`JSON-LD 1.1 API §5.3.2 <https://www.w3.org/TR/json-ld11-api/#value-expansion>`__,
step 2, and `§5.2.2 <https://www.w3.org/TR/json-ld11-api/#iri-expansion>`__, step 4).
A value written as its meaning's CURIE or IRI expands to that IRI as well. A class
that narrows a slot's range to such an enum through ``slot_usage`` or
``attributes`` gets the same entry in its class-scoped context.

The ``text``, ``description`` and ``meaning`` keys map the fields of a structured
``{text, description, meaning}`` value. In these cases the generator logs a
warning that names the enum and the value:

* A value named ``text``, ``description`` or ``meaning`` replaces that key.
* A value that cannot be a JSON-LD term
  (`JSON-LD 1.1 API §4.2.2 <https://www.w3.org/TR/json-ld11-api/#create-term-definition>`__)
  gets no term and does not load as its meaning: the empty string, and a text of the
  form of a keyword, such as ``@foo``.
* A text that contains a ``/``, or a ``:`` that is not its first or last character,
  is a valid term only if it IRI-expands to its own meaning, as ``ex:Red`` does with
  the meaning ``ex:Red``. Such a text gets no term, because it needs none. The
  generator warns if the text expands to another IRI.
* An enum with a value without a ``meaning`` gets no ``@vocab`` coercion, because
  that value would load as an IRI where ``sh:in`` lists it as a literal. All its
  values load as literals, so a value with a ``meaning`` does not match ``sh:in``.

JSON-LD version
^^^^^^^^^^^^^^^

A generated context that uses a JSON-LD 1.1 construct starts with
``"@version": 1.1``. The generator emits three: scoped contexts for enum slots
and for class-level range overrides, and ``@prefix`` (see below). A JSON-LD 1.0
processor would silently ignore them; the number ``1.1`` makes it stop instead
(`JSON-LD 1.1 §1.7 <https://www.w3.org/TR/json-ld11/#syntax-tokens-and-keywords>`__),
and selects JSON-LD 1.1 processing in processors that support both. A context
without such a construct, for example one generated with ``--no-model`` or for a
schema without enums and overrides, has no version line and stays loadable by a
JSON-LD 1.0 processor.

CURIE usage
^^^^^^^^^^^

By default, JSON-LD context keys use the generator's normal slot-name alias. With
``--use-curies``, non-identifier slots use their CURIEs (for example, ``demo_id`` with
``slot_uri: demo:id`` becomes ``demo:id``). Identifier slots marked ``identifier: true``
are an exception: their slot-name key (``id`` in the example) maps to ``@id`` and is
never replaced by a CURIE, even if the slot declares a ``slot_uri``. Class context keys
are CURIE-keyed as well.

The CURIE mode is opt-in. CURIEs are resolved with ``SchemaView.get_curie`` using the
schema's prefixes and default prefix.

Example (``ex`` is the schema's ``default_prefix``):

.. code-block:: yaml

    prefixes:
      ex: https://example.org/
      demo: https://example.org/demo/
    default_prefix: ex

    classes:
      Entity:
        slots:
          - id
          - demo_id

    slots:
      id:
        range: string
        required: true
        identifier: true
      demo_id:
        range: string
        slot_uri: demo:id

With ``gen-jsonld-context --use-curies``, ``id`` remains the context key and maps to
``@id``; ``demo_id`` is keyed as ``demo:id``.

Treatment of OBO prefixes
-------------------------

All OBO ontologies use prefixes that end in underscores (for example
``http://purl.obolibrary.org/obo/PATO_``). Note that the JSON-LD 1.1
spec doesn't allow trailing underscores on simple "flat" prefix maps,
i.e this is not correct:

.. code:: json

   "@context": {
       "PATO": "http://purl.obolibrary.org/obo/PATO_",
        }

It must be represented as:

.. code:: json

   "@context": {
       "PATO": {
            "@id": "http://purl.obolibrary.org/obo/PATO_",
             "@prefix": true
        }

However, the former can still be convenient, so this can be done with
a flag:

.. code:: bash

   gen-jsonld-context --flatprefixes personinfo.yaml > personinfo.context.jsonld

However, this is not recommended and newer applications should switch
to gen-prefix-map:

.. code:: bash

   gen-prefix-map --flatprefixes personinfo.yaml > personinfo.prefixmap.json


Docs
----

Command Line
^^^^^^^^^^^^

``--normalize-prefixes`` is described under :ref:`prefix-normalization`.

.. currentmodule:: linkml.generators.jsonldcontextgen

.. click:: linkml.generators.jsonldcontextgen:cli
    :prog: gen-jsonld-context
    :nested: short

Code
^^^^


.. autoclass:: ContextGenerator
    :members: serialize
