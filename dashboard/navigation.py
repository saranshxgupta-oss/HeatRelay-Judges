"""Presentation destinations and their scope in the foundation build."""

PAGES = {
    "Factory": ("Heat recovery rescue", "Simulated playback · Synthetic schedules · No live monitoring"),
    "Schedule": ("Thermal scheduling", "Synthetic search · Fixed production starts"),
    "Impact": ("Estimated impact", "Illustrative operating costs · Per intervention"),
    "Assumptions": ("Model assumptions", "How to interpret the demonstration"),
}

NOTES = {
    "Impact": (
        ("Thermal energy", "Available heat and demand alone cannot establish recoverable heat."),
        ("Operating benefit", "A cost estimate depends on displaced heating and additional costs."),
        ("Avoided emissions", "Reference factors describe a scenario. They cannot verify plant emissions."),
    ),
    "Assumptions": (
        ("Uncertainty studies", "Schedule compares locked A–C plans under synthetic delays. Prediction Lab uses a separate 30-date fit. HR-12.1-v1 evaluation events are excluded. See UNCERTAINTY_VALIDATION.md for methods and limits."),
        ("Synthetic data", "The four machines illustrate a hypothetical plant. No plant measurements are shown."),
        ("Thermal windows", "A planned thermal start can differ from the production start. Moving a thermal window does not move production."),
        ("Water model", "The prototype models liquid water with density 1 kg/L and specific heat 4.186 kJ/kg·K from 20 to 85 °C. See SCIENTIFIC_VALIDATION.md for sensitivity."),
        ("Recovery limits", "Simulated transfers depend on timing, thermal conditions and permitted connections. Aggregate balance alone cannot establish feasibility. Greedy allocation and bounded search do not guarantee a global optimum. See ASSUMPTIONS.md."),
        ("Operating estimates", "Prices, efficiencies, displacement and event counts are hypothetical. Annual estimates repeat identical events. No measured savings or lifecycle claims are implied."),
        ("Emission references", "IPCC 2006, volume 2, chapter 2, table 2.3 gives 0.20196 kg CO₂/kWh of natural gas on a net calorific basis. The optional India CEA v22 grid reference is 0.675 kg CO₂/kWh. See IMPACT_METHODOLOGY.md for scope and provenance."),
        ("Prediction Lab", "Open from Schedule. MODEL_CARD.md reports synthetic production errors. Predicted minutes never feed the thermal optimizer."),
    ),
}
