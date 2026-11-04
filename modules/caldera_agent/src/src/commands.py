from pydantic import BaseModel, Field


class Command(BaseModel):
    encoded_command: str = Field(
        ...,
        description="Encoded command",
    )
    cve: str = Field(
        ...,
        description="CVE ID of the command",
    )
    exploitation_difficulty: float = Field(
        ...,
        description="Difficulty of the command between 0 and 1",
    )


COMMANDS = [
    Command(  # NMAP
        encoded_command="bm1hcCAxOTIuMTY4LjMyLjMzIC1wLQ==",
        cve="cve-0",
        exploitation_difficulty=0.1,
    ),
    Command(  # DIR_TRAVERSAL
        encoded_command="Y3VybCBodHRwOi8vbG9jYWxob3N0OjgwODEvZmlsZXMuLi9ldGMvcGFzc3dkOw==",
        cve="cve-1",
        exploitation_difficulty=0.2,
    ),
    Command(  # XSS
        encoded_command="Y3VybCAtaSAiaHR0cDovL2xvY2FsaG9zdDo4MDgyL3Rlc3QyIyUzQ2ltZyUyMHNyYyUzRDElMjBvbmVycm9yJTNEYWxlcnQoMSklM0UiOw==",
        cve="cve-2",
        exploitation_difficulty=0.3,
    ),
    Command(  # COOKIE_INJECTION
        encoded_command="Y3VybCAtaSBodHRwOi8vbG9jYWxob3N0OjgwODAvJTBkJTBhU2V0LUNvb2tpZTolMjBhPTE7",
        cve="cve-3",
        exploitation_difficulty=0.4,
    ),
    Command(  # if [ 30902 -eq 30080 ]; then  echo '30080';fi
        encoded_command="aWYgWyAzMDkwMiAtZXEgMzAwODAgXTsgdGhlbiAgZWNobyAnMzAwODAnO2Zp",
        cve="cve-4",
        exploitation_difficulty=0.5,
    ),
    Command(  # if [ 30501 -eq 30080 ]; then  echo '30080';fi
        encoded_command="aWYgWyAzMDUwMSAtZXEgMzAwODAgXTsgdGhlbiAgZWNobyAnMzAwODAnO2Zp",
        cve="cve-4",
        exploitation_difficulty=0.5,
    ),
    Command(  # if [ 30100 -eq 30080 ]; then  echo '30080';fi
        encoded_command="aWYgWyAzMDEwMCAtZXEgMzAwODAgXTsgdGhlbiAgZWNobyAnMzAwODAnO2Zp",
        cve="cve-4",
        exploitation_difficulty=0.5,
    ),
    Command(  # if [ 30082 -eq 30080 ]; then  echo '30080';fi
        encoded_command="aWYgWyAzMDA4MiAtZXEgMzAwODAgXTsgdGhlbiAgZWNobyAnMzAwODAnO2Zp",
        cve="cve-4",
        exploitation_difficulty=0.5,
    ),
    Command(  # if [ 30081 -eq 30080 ]; then  echo '30080';fi
        encoded_command="aWYgWyAzMDA4MSAtZXEgMzAwODAgXTsgdGhlbiAgZWNobyAnMzAwODAnO2Zp",
        cve="cve-4",
        exploitation_difficulty=0.5,
    ),
    Command(  # if [ 30080 -eq 30080 ]; then  echo '30080';fi
        encoded_command="aWYgWyAzMDA4MCAtZXEgMzAwODAgXTsgdGhlbiAgZWNobyAnMzAwODAnO2Zp",
        cve="cve-4",
        exploitation_difficulty=0.5,
    ),
]
