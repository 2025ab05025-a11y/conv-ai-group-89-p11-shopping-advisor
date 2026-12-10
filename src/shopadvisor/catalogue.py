"""Read-only catalogue query with typed arguments and independent result checks."""

import csv
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from .models import BRANDS, CATEGORIES, Constraints


@dataclass(frozen=True)
class Product:
    sku: str
    category: str
    brand: str
    name: str
    price: int
    features: tuple[str, ...]

    @classmethod
    def from_row(cls, row) -> "Product":
        return cls(row["sku"], row["category"], row["brand"], row["name"],
                   int(row["price"]), tuple(sorted(row["features"].split("|"))))


@dataclass(frozen=True)
class SearchResult:
    total: int
    products: tuple[Product, ...]


def seed_rows(path: Path) -> list[tuple]:
    with path.open(encoding="utf-8", newline="") as file:
        products = [Product.from_row(row) for row in csv.DictReader(file)]
    if not products or len({p.sku for p in products}) != len(products):
        raise ValueError("The catalogue requires nonempty data and unique product IDs.")
    for product in products:
        if (product.category not in CATEGORIES or product.brand not in BRANDS
                or not set(product.features) <= CATEGORIES[product.category]
                or product.price < 1 or not product.name or not product.sku):
            raise ValueError(f"Invalid seed product: {product.sku}")
    return [
        (p.sku, p.category, p.brand, p.name, p.price, "|" + "|".join(p.features) + "|")
        for p in products
    ]


def _satisfies(product: Product, constraints: Constraints) -> bool:
    return (
        product.category == constraints.category
        and (constraints.brand is None or product.brand == constraints.brand)
        and (constraints.max_price is None or (
            product.price < constraints.max_price if constraints.strict_max
            else product.price <= constraints.max_price
        ))
        and set(constraints.required) <= set(product.features)
        and not (set(constraints.excluded) & set(product.features))
    )


def filter_catalogue(
    conn: sqlite3.Connection, constraints: Constraints, *, show_all: bool = False
) -> SearchResult:
    constraints.validate(ready=True)
    filters = ["category = ?"]
    values = [constraints.category]
    if constraints.max_price is not None:
        filters.append("price < ?" if constraints.strict_max else "price <= ?")
        values.append(constraints.max_price)
    if constraints.brand is not None:
        filters.append("brand = ?")
        values.append(constraints.brand)
    for feature in constraints.required:
        filters.append("instr(features, ?) > 0")
        values.append(f"|{feature}|")
    for feature in constraints.excluded:
        filters.append("instr(features, ?) = 0")
        values.append(f"|{feature}|")

    # SQL fragments are fixed clauses. Constraint values enter through bindings.
    rows = conn.execute(
        "SELECT sku, category, brand, name, price, features FROM products WHERE "
        + " AND ".join(filters) + " ORDER BY price ASC, sku ASC",
        values,
    )
    products = tuple(
        Product(row["sku"], row["category"], row["brand"], row["name"], row["price"],
                tuple(row["features"].strip("|").split("|")))
        for row in rows
    )
    if any(not _satisfies(product, constraints) for product in products):
        raise RuntimeError("A catalogue result violated the accepted requirements.")
    return SearchResult(len(products), products if show_all else products[:3])
