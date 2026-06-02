#!/bin/bash
# Run once on ECS via Aliyun Workbench (browser terminal), then deploy_remote.py works from dev PC.
mkdir -p ~/.ssh && chmod 700 ~/.ssh
echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAck57JETDGuRMMkx8vX/50yjIdtz0Xll2YV9+mU9uKR administrator@MS-QBEWGGRTRDPT' >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
echo "SSH key added OK"
