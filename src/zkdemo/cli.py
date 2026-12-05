"""Command-line entry point for inspecting ZooKeeper."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="zktest", description="Inspect ZooKeeper and manage service endpoints."
    )
    parser.parse_args()
