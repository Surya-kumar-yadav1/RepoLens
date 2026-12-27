from dataclasses import dataclass

import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

# Tree-sitter builds a syntax tree even from broken code, which is why we can use it on any
# repository. This module only answers "where are the functions and classes?". Cutting the
# file into chunks is the chunker's job.

_PYTHON = Language(tree_sitter_python.language())
_JAVASCRIPT = Language(tree_sitter_javascript.language())
_TYPESCRIPT = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())

_FUNCTION_VALUES = {"arrow_function", "function_expression", "generator_function"}
# Calls that wrap a function without changing what it is, common in React and Express.
_WRAPPERS = {"memo", "React.memo", "forwardRef", "React.forwardRef", "asyncHandler", "catchAsync"}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "use"}
# A new child of one of these starts a new statement or element: a good place to cut.
_BLOCKS = {
    "module", "program", "block", "statement_block", "class_body", "switch_body",
    "interface_body", "object", "jsx_element",
}


@dataclass(frozen=True)
class Symbol:
    name: str
    type: str  # function, method, class, interface, type, enum or route
    start_row: int  # counted from 0, includes the comments and decorators above it
    end_row: int
    parent: str | None = None
    members: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedFile:
    # A class always comes before its methods, which the chunker relies on.
    symbols: tuple[Symbol, ...]
    break_rows: frozenset[int]
    has_error: bool


def grammar_for(path: str, language: str) -> Language | None:
    if language == "python":
        return _PYTHON
    if language == "javascript":
        return _JAVASCRIPT  # this grammar understands JSX too
    if language == "typescript":
        # TSX needs its own grammar: "<Type>value" means different things in .ts and .tsx.
        return _TSX if path.lower().endswith(".tsx") else _TYPESCRIPT
    return None


def parse(source: bytes, grammar: Language) -> ParsedFile:
    root = Parser(grammar).parse(source).root_node
    symbols: list[Symbol] = []
    _collect(root, None, symbols)
    return ParsedFile(tuple(symbols), _break_rows(root), root.has_error)


def _collect(container: Node, parent: str | None, symbols: list[Symbol]) -> None:
    # Looks only at the top level of a file or class. Siblings are walked by index because
    # Node.prev_named_sibling gets slower the further along a node is.
    siblings = container.named_children
    first = 0
    # Python puts a comment above a class's first method just outside the class body.
    if container.type == "block" and container.parent is not None:
        outer = container.parent.named_children
        before = outer[: outer.index(container)]
        first = len(before)
        siblings = before + siblings

    for position in range(first, len(siblings)):
        node = siblings[position]
        found = _identify(node, parent)
        if found is None:
            continue
        name, kind, class_body = found
        index = len(symbols)
        start, end = _leading_row(siblings, position), _end_row(node)
        symbols.append(Symbol(name, kind, start, end, parent))
        if class_body is not None:
            qualified = f"{parent}.{name}" if parent else name
            _collect(class_body, qualified, symbols)
            members = tuple(s.name for s in symbols[index + 1 :] if s.parent == qualified)
            symbols[index] = Symbol(name, kind, start, end, parent, members)


def _identify(node: Node, parent: str | None) -> tuple[str, str, Node | None] | None:
    # "export ..." and "@decorator" wrap the real definition.
    if node.type == "decorated_definition":
        node = node.child_by_field_name("definition") or node
    elif node.type == "export_statement":
        node = (
            node.child_by_field_name("declaration") or node.child_by_field_name("value") or node
        )

    kind = node.type
    function_kind = "method" if parent else "function"

    if kind in (
        "function_definition", "function_declaration",
        "generator_function_declaration", "method_definition",
    ):
        return _name_of(node), function_kind, None
    if kind in ("class_definition", "class_declaration", "abstract_class_declaration"):
        return _name_of(node), "class", node.child_by_field_name("body")
    if kind == "interface_declaration":
        return _name_of(node), "interface", None
    if kind == "type_alias_declaration":
        return _name_of(node), "type", None
    if kind == "enum_declaration":
        return _name_of(node), "enum", None

    # const App = () => {...}
    if kind in ("lexical_declaration", "variable_declaration"):
        for declarator in node.named_children:
            if declarator.type == "variable_declarator" and _is_function(
                declarator.child_by_field_name("value")
            ):
                return _name_of(declarator), function_kind, None
        return None

    # class fields: handleClick = () => {...}
    if kind in ("field_definition", "public_field_definition"):
        if _is_function(node.child_by_field_name("value")):
            name = node.child_by_field_name("name") or node.child_by_field_name("property")
            return _text(name), function_kind, None
        return None

    if kind == "expression_statement" and node.named_children:
        return _identify_statement(node.named_children[0])

    # export default () => {...}
    if _is_function(node):
        return "default", function_kind, None
    return None


def _identify_statement(expression: Node) -> tuple[str, str, None] | None:
    # exports.create = async (req, res) => {...}
    if expression.type == "assignment_expression":
        if _is_function(expression.child_by_field_name("right")):
            return _text(expression.child_by_field_name("left")), "function", None
        return None

    # router.get("/users", async (req, res) => {...})
    if expression.type != "call_expression":
        return None
    callee = expression.child_by_field_name("function")
    arguments = expression.child_by_field_name("arguments")
    if callee is None or arguments is None or callee.type != "member_expression":
        return None
    method = _text(callee.child_by_field_name("property"))
    values = [a for a in arguments.named_children if a.type != "comment"]
    # A route path starts with "/". This keeps cache.get("key", ...) from looking like one.
    if (
        method not in _HTTP_METHODS
        or not values
        or values[0].type != "string"
        or _text(values[0])[1:2] != "/"
    ):
        return None
    if not any(_is_function(value) for value in values[1:]):
        return None
    return f"{method.upper()} {_text(values[0])[1:-1]}", "route", None


def _is_function(node: Node | None) -> bool:
    while node is not None:
        if node.type in _FUNCTION_VALUES:
            return True
        if node.type != "call_expression":
            return False
        arguments = node.child_by_field_name("arguments")
        if _text(node.child_by_field_name("function")) not in _WRAPPERS or arguments is None:
            return False
        # Skip comments such as /* @__PURE__ */ before the wrapped function.
        node = next((a for a in arguments.named_children if a.type != "comment"), None)
    return False


def _leading_row(siblings: list[Node], position: int) -> int:
    # A comment or decorator directly above belongs to the definition.
    start = siblings[position].start_point.row
    index = position - 1
    while index >= 0 and siblings[index].type in ("comment", "decorator"):
        previous = siblings[index]
        if _end_row(previous) < start - 1:
            break  # a blank line separates them
        if index > 0 and _end_row(siblings[index - 1]) == previous.start_point.row:
            break  # a comment at the end of the line above
        start = previous.start_point.row
        index -= 1
    return start


def _end_row(node: Node) -> int:
    row = node.end_point.row
    # A node that ends at column 0 really ended on the line before.
    if node.end_point.column == 0 and row > node.start_point.row:
        row -= 1
    return row


def _break_rows(root: Node) -> frozenset[int]:
    # A loop with our own stack, not recursion: deeply nested code must not overflow Python.
    rows: set[int] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        for child in node.named_children:
            if node.type in _BLOCKS:
                rows.add(child.start_point.row)
            stack.append(child)
    return frozenset(rows)


def _name_of(node: Node) -> str:
    return _text(node.child_by_field_name("name")) or "default"


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None else ""