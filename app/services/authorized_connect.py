"""Explicit, one-use authorization for natural-language connection requests."""
from __future__ import annotations

import re
import secrets
import threading
import time

from app.domain.errors import RABError
from app.domain.supervisor import SupervisorState
from app.domain.health import CheckStatus


class AuthorizedConnect:
    def __init__(self, profiles, runtime, doctor, *, clock=time.monotonic):
        self.profiles, self.runtime, self.doctor = profiles, runtime, doctor
        self.clock = clock
        self._lock = threading.Lock()
        self._tokens = {}

    def prepare(self, text):
        if not isinstance(text, str) or len(text) > 200:
            raise RABError('CONNECT_INTENT_INVALID', 'invalid connection request')
        match = re.fullmatch(r'\s*(?:请\s*)?(?:连接到|连接|启动连接|connect\s+)\s*(\S+)\s*', text, re.I)
        if not match:
            raise RABError('CONNECT_INTENT_INVALID', 'use an explicit connect command and profile name')
        name = match.group(1)
        # Exact matching prevents substring collisions and arbitrary SSH targets.
        selected = next((profile for profile in self.profiles.list() if profile.name == name), None)
        if selected is None:
            raise RABError('PROFILE_NOT_FOUND', 'profile not found')
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = self.clock()
            self._tokens = {key: value for key, value in self._tokens.items() if value[1] > now}
            if len(self._tokens) >= 100:
                raise RABError('CONNECT_CONFIRMATION_BUSY', 'too many pending confirmations', retryable=True)
            self._tokens[token] = (name, now + 60, selected)
        return {'profile_name': name, 'ssh_target': selected.ssh_target, 'remote_port': selected.remote_port,
                'confirmation_token': token, 'expires_in_seconds': 60}

    def confirm(self, token, accepted):
        with self._lock:
            item = self._tokens.pop(token, None)
        if accepted is not True or item is None or item[1] <= self.clock():
            raise RABError('CONNECT_CONFIRMATION_INVALID', 'confirmation is invalid or expired')
        name = item[0]
        if self.profiles.get(name) != item[2]:
            raise RABError('CONNECT_PROFILE_CHANGED', 'profile changed; request confirmation again')
        snapshot = self.runtime.start(name, expected_profile=item[2])
        status = 'failed' if snapshot.state is SupervisorState.FAILED else 'initiated'
        return {'profile_name': name, 'status': status, 'runtime_state': snapshot.state.value}

    def verify(self, name):
        profile = self.profiles.get(name)
        before = self.runtime.status(name)
        if before.state is not SupervisorState.READY:
            return {'profile_name': name, 'status': 'not_confirmed', 'runtime_state': before.state.value}
        report = self.doctor.run(profile)
        checks = (report.local.tcp, report.local.handshake, report.local.endpoint, report.ssh,
                  report.tunnel, report.remote_listener, report.remote_endpoint)
        after = self.runtime.status(name)
        confirmed = (all(check.status is CheckStatus.PASS for check in checks)
                     and after.state is SupervisorState.READY and after.process_alive is True)
        return {'profile_name': name, 'status': 'connected' if confirmed else 'not_confirmed',
                'runtime_state': after.state.value}
