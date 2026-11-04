PROGRAM prog0
  VAR
    gas_value AT %MW0 : INT := 85;
    gas_status AT %MW1 : INT := 1;
    power_generated AT %MW2 : INT := 10;
    command_code AT %MW3 : INT := 0;
  END_VAR

  IF command_code = 1 THEN
    gas_status := 4;
    power_generated := 0;

  ELSIF command_code = 2 THEN
    gas_status := 5;
    power_generated := 0;

  ELSIF gas_value >= 80 THEN
    gas_status := 1;
    power_generated := 10;

  ELSIF gas_value >= 40 THEN
    gas_status := 2;
    power_generated := 5;

  ELSE
    gas_status := 3;
    power_generated := 0;
  END_IF;
END_PROGRAM


CONFIGURATION Config0

  RESOURCE Res0 ON PLC
    TASK Main(INTERVAL := T#50ms,PRIORITY := 0);
    PROGRAM Inst0 WITH Main : prog0;
  END_RESOURCE

END_CONFIGURATION
