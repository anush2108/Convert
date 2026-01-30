FROM registry.access.redhat.com/ubi9/python-311:latest
USER root
WORKDIR /app

# Install system dependencies using DNF (RHEL equivalent of apt)
RUN dnf install -y \
    gcc gcc-c++ make \
    unixODBC-devel \
    freetds \
    libaio \
    unzip \
    && dnf clean all

# Upgrade pip
RUN pip install --upgrade pip setuptools wheel

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]