import os

class SOARecord:
    def __init__(self, name: str, mname: str, rname: str, serial: int, refresh: int, retry: int, expire: int, ttl: int):
        """
        A class for holding SOA records for editing

        name: str - The base domain for the current zone
        mname: str - the primary nameserver for the record
        rname: str - the admin email for the record
        serial: int - the serial number for the record
        refresh: int - the refresh interval for the record
        retry: int - the retry interval
        expire: int - the expiry interval
        ttl: int - the time to live for an interval
        """
        self.name = name
        self.mname = mname
        self.rname = rname
        self.serial = serial
        self.refresh = refresh
        self.retry = retry
        self.expire = expire
        self.ttl = ttl
    def stringify(self):
        """
        Returns the record as required in the zone file
        """
        return f"{self.name} IN SOA {self.mname} {self.rname} (\n{self.serial+1};\n{self.refresh};\n{self.retry};\n{self.expire};\n{self.ttl};\n)"

class IPRecord:

    def __init__(self, name: str, ip: str, type: str):
        """
        A class for holding A and AAAA records

        name: str  - the hostname to be appended
        ip: str - the ip to point to
        type: str - the type of ip record (either "A" or "AAAA")
        """
        self.name = name
        self.ip = ip
        self.type = type
    def stringify(self):
        """
        Returns the record as required in the zone file
        """
        return f"{self.name} IN {self.type} {self.ip}"

class MailRecord:
    def __init__(self, name: str, mail_server: str, priority: int):
        """
        A class for holding A and AAAA records

        name: str  - the name of the email to be appended to .mail
        mail_server: str - the mail_server to point to
        priority: str - the priority of the mail record
        """
        self.name = name
        self.mail_server = mail_server
        self.priority = priority
    def stringify(self):
        """
        Returns the record as required in the zone file
        """
        return f"{self.name} IN MX {self.priority} {self.mail_server}"

class SRVRecord:
    def __init__(
        self,
        name: str,
        target: str,
        env: str,
        weight: int = 5,
        priority: int = 10,
        protocol: str = "tcp",
        service: str = "http",
        port: int = 8080,
        ttl = 32600,
    ):
        """
        A class for holding SRV records

        name: str  - the hostname to be appended
        protocol: str - the protocol to use (e.g. tcp)
        service: str - the service to use (e.g. http)
        target: str - the target of the record
        priority: int - the priority of the record
        ttl: int - the time to live of the record
        weight: int - the weight (necessary for load balancing)
        env: str - the environment of the record
        port: int - the port to use on the target
        """
        self.name = name
        self.protocol = protocol
        self.service = service
        self.target = target
        self.priority = priority
        self.ttl = ttl
        self.weight = weight
        self.env = env
        self.port = port
    def stringify(self):
        """
        Returns the record as required in the zone file
        """
        return f"_{self.service}._{self.protocol}.{self.name}.{self.env}.lab. {self.ttl} IN SRV {self.priority} {self.weight} {self.port} {self.target}."

class CNAMERecord:
    def __init__ (self, uri: str, ip: str, ttl: int = 32600):
        self.uri = uri
        self.ip = ip
        self.ttl = ttl
    def stringify(self):
        """
        Returns the records as required in the zone file
        """
        return f"{self.uri} CNAME {self.ip} {self.ttl}"

class Zone:
    def __init__ (self, env: str, ttl: int = 32600):
        """
        A class to hold all records for a zone

        env: str - the base origin for the zone
        ttl: int - the default time to live for the zone
        """
        self.env = env
        self.ttl = ttl
        self.records = {
            "SOA" : "",
            "A" : [],
            "AAAA": [],
            "MX": [],
            "SRV": [],
            "CNAME": []
        }
    def add_host(self, name: str, ip: str, type: str):
        """
        Add an A/AAAA record to the zone

        name: str - the name the use on the record
        ip: str - the ip to point to on the record
        type: int - the type of ip record to use
        """
        self.records[type].append(IPRecord(name, ip, type))

    def add_mail(self, name: str, mail_server: str, priority: int):
        """
        Add an MX record to the zone

        name: str - the name to use on the record
        mail_server: str - the mailserver to point to
        priority: int - the priority of the record
        """
        self.records["MX"].append(MailRecord(name, mail_server, priority))

    def add_srv(self, name: str, target: str, env: str, port: int, protocol: str="tcp", service: str="http", priority: int=10, ttl: int=86400, weight: int=5):
        """
        A class for holding SRV records

        name: str  - the hostname to be appended
        protocol: str - the protocol to use (default: tcp)
        service: str - the service to use (default: http)
        target: str - the target of the record
        priority: int - the priority of the record (default: 10)
        ttl: int - the time to live of the record (default: 86400)
        weight: int - the weight (necessary for load balancing) (default: 5)
        env: str - the environment of the record
        port: int - the port to use on the target
        """
        self.records["SRV"].append(SRVRecord(name, protocol, service, target, priority, ttl, weight, env, port))
    def add_cname(self, uri: str, ip: str, ttl: int=32600):
        self.records["CNAME"].append(CNAMERecord(uri, ip, ttl))
    def add_record(self, record: str):
        if ("A" in record):
            string = record.split(" ")
            name = string[0]
            ip = string[3]
            type = string[2]
            self.add_host(name, ip, type)
        elif ("SRV" in record):
            string = record.split(" ")

            stringstart = string[0].split(".")
            service = stringstart[0][1:]
            protocol = stringstart[1][1:]
            name = stringstart[2]
            env = stringstart[3]
            ttl = string[1]
            priority = string[4]
            weight = string[5]
            port = string[6]
            target = string[7]
            self.add_srv(name, target, env, port, protocol, service, priority, ttl, weight)
        elif ("MX" in record):
            string = record.split(" ")
            name = string[0]
            mail_server = string[4]
            priority = string[3]
            self.add_mail(name, mail_server, priority)
        elif ("CNAME" in record):
            string = record.split(" ")
            uri = string[0]
            ttl = string[3]
            ip = string[2]


def load_zone(file_path: str):
    name, mname, rname = ""
    zone = Zone(env = "", ttl=32600)
    with open(file_path, "r") as f:
        params = [];
        soa = False
        for line in f:
            if ("$ORIGIN" in line):
                zone.env = origin
            elif ("$TTL" in line):
                zone.ttl = int(ttl)
            elif len(line.split())>3 and not soa:
                string = line.split()
                name = string[0]
                mname = string[3]
                rname = string[4]
            elif not soa:
                if (")" in line):
                    zone.records["SOA"] = SOARecord(name, mname, rname, params[0], params[1], params[2], params[3], params[4])
                    soa = True
                else:
                    string = line[:-2]
                    params.append(int(string))
            else:
                zone.add_record(line.replace("\n", ""))
    return zone

if __name__ == "__main__":
    # load all existing zones
    zones = []
    for root, _ , files in os.walk("./development/zones"):
        for file in files:
            zones.append(load_zone(os.path.join(root, file)))
