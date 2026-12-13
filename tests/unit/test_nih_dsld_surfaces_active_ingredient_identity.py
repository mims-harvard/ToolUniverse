"""Guard: NIHDSLD_get_label carries each active ingredient's own identity.

DSLD answers every active ingredient row with the FDA ``uniiCode``, the
normalised ``ingredientGroup`` and ``alternateNames`` -- the same three the
wrapper already surfaced for the inactive ("other") ingredients -- plus the
per-ingredient ``dailyValueTargetGroup`` that says which population the %DV is
for and, in its ``footnote``, why a %DV is or is not established.

``_flatten_ingredients`` on origin/main dropped all five from the active
ingredients: it returned name/category/amount/unit/percent_daily_value/
per_serving_*/notes only. For a tool whose description promises "every
ingredient" that is the substance of the answer, and the asymmetry with the
inactive ingredients (which kept unii/group/alt) made it plainly unintended.

Each assertion names the field and the real upstream value it must carry; each
fails on the pre-fix flattener. Deterministic -- the fixture is a trimmed copy
of the live ``ingredientRows`` shape (product 29011, Vitamin C; and a
turmeric row whose %DV is "Daily Value (DV) Not Established").
"""

from tooluniverse.nih_dsld_tool import _flatten_ingredients

# Trimmed copies of real DSLD /label/{id} ingredientRows entries.
_VITAMIN_C_ROW = {
    "name": "Vitamin C",
    "category": "vitamin",
    "ingredientGroup": "Vitamin C",
    "uniiCode": "PQ6CK8PD0R",
    "alternateNames": ["Ascorbic Acid"],
    "notes": "",
    "quantity": [
        {
            "quantity": 60,
            "unit": "mg",
            "servingSizeQuantity": 1,
            "servingSizeUnit": "Tablet(s)",
            "dailyValueTargetGroup": [
                {
                    "name": "Adults and children 4 or more years of age",
                    "percent": 100,
                    "footnote": None,
                }
            ],
        }
    ],
}

# An ingredient whose %DV is not established: percent is null and the label's
# own footnote is the explanation the caller otherwise cannot see.
_TURMERIC_ROW = {
    "name": "Turmeric",
    "category": "botanical",
    "ingredientGroup": "Turmeric",
    "uniiCode": None,
    "alternateNames": [],
    "notes": "",
    "quantity": [
        {
            "quantity": 600,
            "unit": "mg",
            "servingSizeQuantity": 1,
            "servingSizeUnit": "Veggie Capsule(s)",
            "dailyValueTargetGroup": [
                {
                    "name": "Adults and children 4 or more years of age",
                    "percent": None,
                    "footnote": "Daily Value (DV) Not Established",
                }
            ],
        }
    ],
}


def test_active_ingredient_carries_unii_and_group_and_alternates():
    """The substance's own identity, dropped on origin/main."""
    (vit_c,) = _flatten_ingredients([_VITAMIN_C_ROW])
    assert vit_c["unii_code"] == "PQ6CK8PD0R", "FDA UNII for the active ingredient"
    assert vit_c["ingredient_group"] == "Vitamin C", "DSLD normalised ingredient name"
    assert vit_c["alternate_names"] == ["Ascorbic Acid"], "ingredient synonyms"


def test_parity_with_inactive_ingredient_identity_fields():
    """Active ingredients now expose the same identity keys other_ingredients do."""
    (vit_c,) = _flatten_ingredients([_VITAMIN_C_ROW])
    for key in ("ingredient_group", "unii_code", "alternate_names"):
        assert key in vit_c, f"active ingredient missing {key!r} that inactive carries"


def test_percent_daily_value_context_is_surfaced():
    """The %DV target group and footnote explain the number (or the null)."""
    (vit_c,) = _flatten_ingredients([_VITAMIN_C_ROW])
    assert vit_c["percent_daily_value"] == 100
    assert (
        vit_c["daily_value_target_group"]
        == "Adults and children 4 or more years of age"
    )

    (turmeric,) = _flatten_ingredients([_TURMERIC_ROW])
    assert turmeric["percent_daily_value"] is None
    # Without this, a null %DV looks like missing data rather than "none set".
    assert turmeric["percent_daily_value_footnote"] == "Daily Value (DV) Not Established"
