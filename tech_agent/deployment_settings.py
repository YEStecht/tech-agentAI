"""Deployment settings shared by the student access and usage guards."""

import os


def get_setting(name, default=""):
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value is not None:
            return str(value).strip()
    except (FileNotFoundError, KeyError):
        pass
    return os.getenv(name, default).strip()


def get_positive_int(name, default):
    value = get_setting(name, str(default))
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive integer.") from exc
    if number < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return number
