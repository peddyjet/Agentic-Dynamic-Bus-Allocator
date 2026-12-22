from typing import List, Optional, Dict
import numpy as np
from haversine import haversine
from reasoning.models.network_graph import StopNode, Edge
import heapq

def a_star(start : StopNode, goal : StopNode) -> Optional[List[Edge]]:

    # The heuristic "f" is the haversine distance between the current node and the goal node.
    def heuristic(this_node : StopNode) -> float:
        return haversine((this_node.latitude, this_node.longitude), (goal.latitude, goal.longitude))

    # To ensure the heap does not crash, we add a tiebreaker to the heap so no heap element is identical.
    counter = 0

    frontier = []
    heapq.heappush(frontier, (heuristic(start), counter, 0, start)) # f, tiebreak, g, node

    # A set of nodes that have been fully explored.
    explored : set = set()

    # A mapping of nodes to the edge that led to them, so we can retrace our steps.
    came_from : Dict[int, Edge] = {}

    # A mapping of nodes to the best g value found so far, so we can avoid exploring worse paths.
    best_g : Dict[int, float] = {start.id: 0}

    while len(frontier) > 0:

        # Get the top path cost and node from the frontier.
        _, _, g, node = heapq.heappop(frontier)

        # Retrace our steps if we hit the goal. =
        if node.id == goal.id:
            path = []
            retrace_node = node
            while retrace_node.id != start.id:
                edge = came_from[retrace_node.id]
                path.append(edge)
                retrace_node = edge.source

            return path

        # If we have already explored the node, continue looking through the frontier for a better path.
        if node.id in explored:
            continue

        # Otherwise, mark this node as now explored.
        explored.add(node.id)


        # For each edge from this node, calculate the new g value and add it to the frontier if it is better than any previously found path to that node.
        for edge in node.edges:
            new_g = g + edge.seconds_to_travel
            if edge.target.id not in explored and new_g < best_g.get(edge.target.id, float('inf')):
                best_g[edge.target.id] = new_g
                counter += 1
                came_from[edge.target.id] = edge
                heapq.heappush(frontier,
                               (heuristic(edge.target) + new_g, counter, new_g, edge.target))


    # If the goal was never reached, fail gracefully and return None.
    return None

def distance_calculator(start : StopNode, goal : StopNode) -> float:
    path = a_star(start, goal)
    if path is not None:
        return np.sum([edge.seconds_to_travel for edge in path])
    km = haversine((start.latitude, start.longitude), (goal.latitude, goal.longitude))
    return (km / 32) * 3600
