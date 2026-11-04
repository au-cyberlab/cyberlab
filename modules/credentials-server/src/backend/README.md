# Summary

A flask app that creates and handles credentials for CyberLab access

# Running the app

First, install the dependencies

```sh
pip install -r requirements.txt
```

Replace `<HOME>` with the home of non-root user:

```sh
sed 's/<OS>/'ubuntu'/g' main.py > main.py
```

Then, run the flask server

```sh
cd src
flask --app ./main.py --host=0.0.0.0
```
You should be able to access the server on port `8000`.



## Key generation 

If you just need to generate a number of 

```sh
python3 wg_key_generation.py <count> <wg_cidr> <allowed_ip_cidr>
```
