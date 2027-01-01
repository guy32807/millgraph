"""Takes the place of pyoxigraph: the same graph engine, built for the browser."""

import json

import demo_host


class Term:
    def __init__(self, value):
        self.value = value


class NamedNode(Term):
    pass


class Literal(Term):
    def __init__(self, value, datatype):
        super().__init__(value)
        self.datatype = Term(datatype)


class QuerySolutions(list):
    variables: list[Term]


def term(found):
    if found is None:
        return None
    if found["type"] != "literal":
        return NamedNode(found["value"])
    return Literal(found["value"], found.get("datatype", "http://www.w3.org/2001/XMLSchema#string"))


class Store:
    def __init__(self):
        self.js = demo_host.graph()

    def query(self, sparql, use_default_graph_as_union=False):
        answer = json.loads(demo_host.ask(self.js, sparql))
        names = answer["head"]["vars"]
        found = QuerySolutions({n: term(row.get(n)) for n in names} for row in answer["results"]["bindings"])
        found.variables = [Term(n) for n in names]
        return found

    def update(self, sparql):
        self.js.update(sparql)
