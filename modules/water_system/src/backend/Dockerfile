FROM openmodelica/openmodelica:v1.26.7-ompython

USER root
RUN useradd -m -s /bin/bash omuser
USER omuser

RUN echo 'updatePackageIndex(); installPackage(OpenHPL);' > /tmp/install_hpl.mos && \
    omc /tmp/install_hpl.mos && \
    rm /tmp/install_hpl.mos

WORKDIR /app

# install flask project dependencies
COPY backend/requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt

# copy flask project code to container at /app directory
COPY backend/ .

ENV PATH="/home/omuser/.local/bin:${PATH}"

EXPOSE 5000


CMD ["flask", "--app", "main.py", "run", "--host=0.0.0.0"]
