# 0005 Products are copies of the platform, kept in step with patches

Status: Accepted

## Context

Several products need the same accounts, workspace, monitoring, operations and installer. A shared library would need versioned interfaces across Python, TypeScript, shell scripts, nginx and compose files, which is a large cost for a small team.

## Decision

A product starts as a copy of App Base renamed by `scripts/new-product.py`. It adds its own package, tables and tabs through a few extension points (`app/product.tsx`, `app/register.ts`, `tab_access.PRODUCT_TABS`, its routers in `main.py`). Platform fixes are made in App Base first and applied to each product as patches.

## Consequences

- Each product is self-contained and can be released on its own.
- Platform files must stay identical across products, or patches stop applying. Product code belongs in product files.
- A fix has to be propagated deliberately; it does not arrive by upgrading a dependency.
