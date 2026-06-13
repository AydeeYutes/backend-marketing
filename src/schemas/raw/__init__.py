"""Source-faithful *Raw* schemas — gate 1 of the data-quality pipeline.

One module per source (shopify, amazon, aliexpress). Each ``*Raw`` model mirrors
the exact shape a source returns and enforces validate-or-drop semantics before
anything is normalized into the canonical tables.
"""
