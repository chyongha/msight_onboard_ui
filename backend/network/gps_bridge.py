"""
Bridges vehicle gps information with msight ui: subscribes to the GPS/INS
driver's /ins/nav_sat_fix topic and forwards each fix to the backend over UDP.

Run with ROS2's Python (it needs rclpy), after sourcing the ROS workspace:
    python3 backend/network/gps_bridge.py
GPS_TARGET_HOST and EGO_UDP_PORT come from deploy.env (through core/config.py),
so nothing needs exporting first.
"""
import json
import os
import socket
import sys

# run as a script, Python only puts this folder on the path; backend/ is needed for `core`
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import NavSatFix

from core import config  # reads deploy.env / deploy.local.env; standard library only, safe under ROS's Python

GPS_TARGET_HOST = config.GPS_TARGET_HOST  # where the backend runs
EGO_UDP_PORT = config.EGO_UDP_PORT


class GpsBridge:
    def __init__(self, parent_node: Node):
        self.node = parent_node
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.target = (GPS_TARGET_HOST, EGO_UDP_PORT)

        self.node.create_subscription(
            NavSatFix,
            '/ins/nav_sat_fix',
            self._on_fix,
            10
        )
        self.node.get_logger().info(f'Forwarding GPS fixes to {GPS_TARGET_HOST}:{EGO_UDP_PORT}')

    def _on_fix(self, msg):
        timestamp = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
        payload = {
            'lat': msg.latitude,
            'lon': msg.longitude,
            'timestamp': timestamp,
        }
        self.sock.sendto(json.dumps(payload).encode('utf-8'), self.target)

    def close(self):
        self.sock.close()


def main(args=None):
    rclpy.init(args=args)
    node = Node('gps_bridge_node')
    bridge = GpsBridge(node)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.close()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
