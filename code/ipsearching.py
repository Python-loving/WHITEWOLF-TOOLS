import os
import requests
import random
from colorama import Fore

def ipsearching() -> None:
    os.system("cls")
    combien = int(input(f"""{Fore.RED}
            ██ █████▄   ▄█████ ██████ ▄████▄ █████▄  ▄█████ ██  ██ ██████ █████▄
            ██ ██▄▄█▀   ▀▀▀▄▄▄ ██▄▄   ██▄▄██ ██▄▄██▄ ██     ██████ ██▄▄   ██▄▄██▄
            ██ ██       █████▀ ██▄▄▄▄ ██  ██ ██   ██ ▀█████ ██  ██ ██▄▄▄▄ ██   ██

            Choisis combien tu veux chercher d'ip valide (Example: 10) : """))

    webhook = input("Met ton webhook pour recevoir les bonne ip : ")

    for _ in range(combien):
        ip = ".".join(str(random.randint(0, 255)) for _ in range(4))

        try:
            r = requests.get(
                f"http://{ip}",
                timeout=3
            )

            if r.status_code == 200:
                data_to_send = {
                    "content": f"**IP Fonctionel** `{ip}`",
                    "username": "WhiteWolf",
                    "avatar_url": "https://i.postimg.cc/nhfNtJbK/f65aba67730462b50f7ec15c4bdb605d.jpg"
                }
                requests.post(webhook, json=data_to_send)

            else:
                print(f"{Fore.RED}reponse http : {ip} ({r.status_code})")

        except requests.RequestException:
            print(f"{Fore.RED}Mauvaise ip : {ip}")

if __name__ == "__main__":
    ipsearching()