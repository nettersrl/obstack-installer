"""Verify the console login in an isolated Firefox profile with installation trust."""

import argparse
import json
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support.ui import WebDriverWait

parser = argparse.ArgumentParser()
parser.add_argument("state", type=Path)
parser.add_argument("--geckodriver", required=True)
args = parser.parse_args()
_, domain, port = json.loads((args.state / "installation.json").read_text())
user = json.loads((args.state / "tenant.json").read_text())["email"]
options = webdriver.FirefoxOptions()
options.add_argument("-headless")
options.accept_insecure_certs = False
options.profile = str(args.state / "browser")
options.set_preference("security.default_personal_cert", "Select Automatically")
with webdriver.Firefox(options=options, service=Service(args.geckodriver)) as driver:
    driver.get(f"https://{domain}:{port}/login")
    wait = WebDriverWait(driver, 35)
    email = wait.until(
        lambda browser: browser.find_element(By.CSS_SELECTOR, 'input[type="email"]')
    )
    email.send_keys(user)
    pwd = driver.find_element(By.CSS_SELECTOR, 'input[type="password"]')
    pwd.send_keys(json.loads((args.state / "credentials.json").read_text())["admin"])
    pwd.submit()
    wait.until(lambda browser: "/login" not in browser.current_url)
    wait.until(
        lambda browser: browser.find_elements(
            By.CSS_SELECTOR,
            'nav[aria-label="Sections"], button[aria-label="Open navigation"]',
        )
    )
    driver.refresh()
    wait.until(
        lambda browser: browser.find_elements(
            By.CSS_SELECTOR,
            'nav[aria-label="Sections"], button[aria-label="Open navigation"]',
        )
    )
    print("Firefox authenticated and restored its session at", driver.current_url)
