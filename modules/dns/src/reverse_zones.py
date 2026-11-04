from yaml import safe_load, YAMLError

with open("./reverse_zones.yml") as file:
    try:
        data = safe_load(file)
    except YAMLError as e:
        print(e)
        exit()
