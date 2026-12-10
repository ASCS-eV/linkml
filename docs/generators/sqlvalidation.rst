SQL Validation
==============

Overview
--------

The SQL Validation generator creates SQL queries that identify data entries violating LinkML schema constraints.
When executed against a database, the query returns a table listing all constraint violations with standardized columns:

- **table_name**: The class/table name where the violation occurred
- **column_name**: The slot/column name that violated the constraint
- **constraint_type**: Type of constraint violated (required, range, pattern, enum, identifier, key, unique_key)
- **record_id**: ID of the violating record
- **invalid_value**: The value that violates the constraint

For example, if a Person record has an age of 200 that exceeds the maximum allowed value, running the generated
validation query would return:

.. list-table::
   :header-rows: 1

   * - table_name
     - column_name
     - constraint_type
     - record_id
     - invalid_value
   * - Person
     - age
     - range
     - P001
     - 200

Example Output
--------------

A generated sql query for the `personinfo.yml` schema with `sqlite` syntax.

`personinfo.sql <https://github.com/linkml/linkml/tree/main/examples/PersonSchema/personinfo/sqlvalidation/personinfo.sql>`_

Rules
-----

A class's `rules <https://w3id.org/linkml/rules>`_ become queries that report the rows
meeting a rule's preconditions but not its postconditions. The metamodel defines ``rules``
as "the collection of rules that apply to all members of this class", and an instance of a
class is a member of each of its ancestors by ``is_a`` and ``mixins``, so a table is checked
against the rules of its class and of all its ancestors, abstract classes and mixins
included. A rule with ``deactivated: true`` is skipped. In a slot condition,
``value_presence: PRESENT`` asks for a value (``IS NOT NULL``) and ``ABSENT`` for none
(``IS NULL``); ``value_presence`` takes precedence over ``required``.

With the default ``gen-sqltables`` layout (``--use-foreign-keys``), a rule that refers to a
slot without a matching column in the class's table (such as a multivalued slot moved to a
linking table, an inlined or identifier-less object slot stored as ``<slot>_<pk>``, or a slot
absent on a descendant class) is skipped with a warning so the remaining checks still run.
Pass ``--no-use-foreign-keys`` when validating tables created by
``gen-sqltables --no-use-foreign-keys``, where multivalued and object slots stay columns of
the class's table. A rule whose precondition contains an unsupported combinator or slot
operator is skipped with a warning rather than dropping that precondition. ``elseconditions``,
``bidirectional`` and ``open_world`` are not translated.

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.sqlvalidationgen

.. click:: linkml.generators.sqlvalidationgen:cli
    :prog: gen-sqlvalidation
    :nested: short

Code
^^^^


.. autoclass:: SQLValidationGenerator
    :members: serialize
