import ssl
import socket


def test_esxi_connection(host: str, port: int, username: str, password: str, timeout: int = 10) -> tuple[bool, str]:
    try:
        from pyVim.connect import Disconnect, SmartConnect
    except ImportError:
        return False, "pyVmomi n'est pas installé. Installez les dépendances Python du projet."

    service_instance = None
    previous_timeout = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(timeout)
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=host,
            user=username,
            pwd=password,
            port=port,
            sslContext=context,
            connectionPoolTimeout=timeout,
        )
        about = service_instance.content.about
        return True, f"Connexion réussie à ESXi ({about.fullName})."
    except Exception as exc:
        return False, f"Connexion ESXi échouée : {exc}"
    finally:
        socket.setdefaulttimeout(previous_timeout)
        if service_instance is not None:
            Disconnect(service_instance)
