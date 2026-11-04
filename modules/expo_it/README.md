# EXPO-IT exercise settings

`values.yml` supplies EXPO-IT's module defaults. Its `exercise_defaults` section holds the example exercise settings outside CyberLab's merged `environment_vars`, so a lab override replaces an exercise list or map instead of appending or merging it. Deployment-specific image details and credentials remain in `configs/infrastructure/expo_it.yml`. To change a default for a deployment, add the corresponding `expo_*` variable under `labs.expo_it.systems[0].config.environment_vars` in that lab file. For example:

```yaml
labs:
  expo_it:
    systems:
      - system: expo_it
        config:
          environment_vars:
            expo_scoring_starting_points: 1500
```

The same method works for `expo_scoring_penalties`, `expo_phases`, `expo_pages`, `expo_teams`, and `expo_example_users`. Each supplied variable replaces the complete default value for that variable: if you override `expo_pages`, include every page you want configured. If you override `expo_teams`, keep `expo_example_users` consistent with the new team IDs (or set it to `[]` to skip example accounts).

## Inventory without template expressions

Keep inventory configuration literal. To publish a Power System automatically,
set `expo_config_profile: power_system` in its host variables and add
`expo_it_config: latest` under its manifest's `dependencies.patch`. The patch
resolves the EXPO-IT address, API key, and Power System endpoints during playbook
execution. It uses team `bt01` / `Blue Team 01` by default; literal
`expo_config_team_id` and `expo_config_team_name` variables can override them.
Exactly one EXPO-IT host must be present in the inventory.

The module's `.j2` files generate application configuration after inventory has
loaded. They do not require Jinja expressions in inventory or a change to
CyberLab's inventory-writing code. Custom API publishers can still provide
literal `expo_config_url`, `expo_config_source_id`, credentials, and a literal
`expo_config_manifest` instead of selecting the Power System profile.
