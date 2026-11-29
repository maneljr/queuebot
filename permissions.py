"""Aplica permissoes recebidas via updates; nunca consulta a rede."""
from copy import copy

from telethon import types, utils


class PermissionState:
    def __init__(self, channel):
        self.channel = channel
        self.last_default_version = None

    def apply(self, update):
        """Retorna a fonte usada ou 'refresh' quando o snapshot e insuficiente.

        _entities e uma interface interna verificada no Telethon 1.45.0.
        Se ela mudar ou trouxer um Channel min, usamos consulta explicita.
        A ordenacao global dos updates continua a cargo do Telethon.
        """
        if isinstance(update, types.UpdateChatDefaultBannedRights):
            if utils.get_peer_id(update.peer) != utils.get_peer_id(self.channel):
                return 'ignored'
            if not isinstance(update.default_banned_rights, types.ChatBannedRights):
                return 'refresh'
            version = update.version
            if version > 0 and self.last_default_version is not None:
                if version <= self.last_default_version:
                    return 'ignored'
                if version != self.last_default_version + 1:
                    self.last_default_version = version
                    return 'refresh'
            if version > 0:
                self.last_default_version = version
            channel = copy(self.channel)
            # Restricoes individuais, saida e administracao sao preservadas.
            channel.default_banned_rights = update.default_banned_rights
            self.channel = channel
            return 'event_default_rights'
        if isinstance(update, types.UpdateChannel):
            if update.channel_id != self.channel.id:
                return 'ignored'
            entities = getattr(update, '_entities', None)
            channel = entities.get(utils.get_peer_id(self.channel)) if isinstance(entities, dict) else None
            if (isinstance(channel, types.Channel) and channel.id == self.channel.id
                    and not channel.min and channel.megagroup):
                self.channel = channel
                return 'event_channel'
        return 'refresh'
