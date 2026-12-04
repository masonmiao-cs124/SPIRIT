// JavaScript companion for the original PidCanvas Python class.
// Keep this file in the same folder as pid_canvas.py.

// parses the value
const copy = value => JSON.parse(JSON.stringify(value));

export default {
  // Values received from the Python PidCanvas class.

  // The class for the props
  // props is used in the pid_canvas
  props: {
    components: { // component types is an array
      type: Array,
      default: () => [],
    },
    connections: { // connectin type is an array
      type: Array,
      default: () => [],
    },
    editable: { // editable is a boolean value
      type: Boolean,
      default: true,
    },
  },

  // Events sent back to Python.
  emits: [ // our array of string mesage that notifies are pid_canvas.py
    'component-moved',
    'component-selected',
    'connection-created',
    'conection-moved'
  ],

  // Browser-side state.
  data() { // data function
    return {
      nodes: copy(this.components), // returns the array of components
      pipes: copy(this.connections), // returns the array of connections

      lastComponents: JSON.stringify(this.components), // stringifiess the array of components
      lastConnections: JSON.stringify(this.connections), // stringifies the array of connections

      // sets the objects to the correspoinding default values.
      selected: null,
      pending: null,
      dragging: null,
      hoverId: null,

      tooltipX: 0,
      tooltipY: 0,

      message: '',
      connectionCounter: 0,
    };
  },

  // Respond to property updates from Python.
  watch: {
    components: { // component member
      deep: true,

      handler(value) {
        const signature = JSON.stringify(value); // stringifies the value 

        // The original Python wrapper retains its initial props while
        // updates arrive through run_method. Avoid resetting those
        // updates when Edit mode changes.
        if (signature === this.lastComponents) { // checks if the value is the only one in the array
          return;
        }
        // if not we update the lastcomponent with newly changed data of the signature
        this.lastComponents = signature; 

        for (const node of value) {
          // for each node of values we pass the node to the component
            /* ex: value = [
              { id: 'tank-1', x: 100 },
              { id: 'valve-1', x: 300 },
            ]; */
          this.addComponent(node);
        }
      },
    },

    connections: { // connections handler/deep members
      deep: true,

      handler(value) {
        /* example of an input : value = [
                {
                  id: 'pipe-1',
                  source_component: 'tank-1',
                  source_port: 'top',
                  target_component: 'valve-1',
                  target_port: 'bottom',
                },
                {
                  id: 'pipe-2',
                  source_component: 'valve-1',
                  source_port: 'top',
                  target_component: 'sensor-1',
                  target_port: 'process',
                },
              ];*/
        const signature = JSON.stringify(value); // stringifies the values

        if (signature === this.lastConnections) {
          return; //checks if the signatures is the same as previous else it updates it
        }

        this.lastConnections = signature; // updates list with the signature

        for (const pipe of value) { // for all the pipes in the passed variable
          const existing = this.pipes.find( // finds the pipes based on the pipe id and sets the id to existing
            p => p.id === pipe.id
          );

          if (existing) { // if it has an existing value we deep copy the pipe to the existing variable to hold all the opjects
            Object.assign(existing, copy(pipe)); 
          } else {
            this.pipes.push(copy(pipe)); // else we push the copy of this pipe into the array of pipes.
          }
        }
      },
    },

    editable(value) { // checks if editable is true
      if (!value) { // if it is not editable we set the pending and dragging values set to null
        this.pending = null;
        this.dragging = null;
      }
    },
  },

  computed: { 
    hovered() { // returns the node id if it is hovered over it
      return this.nodes.find(
        n => n.id === this.hoverId
      );
    },
  },

  methods: {
    // Called by Python:
    // self.run_method("addComponent", component.as_dict())
    addComponent(component) { 
      const existing = this.nodes.find(// finds node id based on the component id passed and sets the existing to it
        n => n.id === component.id
      );

      if (existing) { // if it exists we deep copy the object to the existing variable
        Object.assign(existing, copy(component));
      } else { // else we push the node to the components
        this.nodes.push(copy(component));
      }
    },

    deleteComponent(componentId) { 
      // if component is not editable we don't touch it
      if (!this.editable) {
        return;
      }

      // Keep every component except the one being deleted.
      this.nodes = this.nodes.filter(
        node => node.id !== componentId
      );

      // Keep only pipes that are not attached to that component.
      this.pipes = this.pipes.filter(
        pipe =>
          pipe.source_component !== componentId &&
          pipe.target_component !== componentId
      );
      // if the component ID is selected we set the selected equal to null
      if (this.selected === componentId) {
        this.selected = null;
      }
      // if the pending component is the compenet id we can just cancel the connection, meaning it was not connected
      if (this.pending?.component === componentId) {
        this.cancelConnection();
      }
    },

    // Called by Python:
    // self.run_method("setComponentState", component_id, changes)
    setComponentState(componentId, changes) { 
      const node = this.nodes.find(  // sets the node to the component id
        n => n.id === componentId
      );

      if (node) { // if node is available we deep copy it
        Object.assign(node, changes);
      }
    },

    // Half of each symbol's width and height.
    halfSize(node) { 
      if (node.kind === 'tank') {
        return { x: 42, y: 64 }; 
      }

      if (node.kind === 'solenoid_valve') {
        return { x: 28, y: 25 };
      }

      return { x: 25, y: 25 };
    },

    // Port coordinates relative to the component's center.
    localPort(node, port) {
      const size = this.halfSize(node);

      const positions = {
        left: {
          x: -size.x,
          y: 0,
        },
        right: {
          x: size.x,
          y: 0,
        },
        top: {
          x: 0,
          y: -size.y,
        },
        bottom: {
          x: 0,
          y: size.y,
        },
      };

      return positions[port.side] || { x: 0, y: 0 };
    },

    // Convert a component port into diagram coordinates.
    // Rotation is included in the calculation.
    endpoint(componentId, portId) {
      // finds the node based on the componentID and sets the node to it
      const node = this.nodes.find(
        n => n.id === componentId
      );
      // if node exists set the port to find the specified port Id in ports list
      const port = node?.ports.find(
        p => p.id === portId
      );
      // if the port is not available return
      if (!port) {
        return null;
      }
      // set the local port based on the particular node and port specified
      const local = this.localPort(node, port);

      const directions = {
        left: [-1, 0],
        right: [1, 0],
        top: [0, -1],
        bottom: [0, 1],
      };
      // set the directions based on the port side ored with the center
      const direction = directions[port.side] || [0, 0];
      // set the angle to a fraction of pi to be used in cos and sin
      const angle = (node.rotation || 0) * Math.PI / 180;
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);

      // returns where the pipes are attached (x,y) and where they extend outside the port (dx,dy)
      return {
        x: node.x + local.x * cos - local.y * sin,
        y: node.y + local.x * sin + local.y * cos,

        dx: direction[0] * cos - direction[1] * sin,
        dy: direction[0] * sin + direction[1] * cos,
      };
    },

    // Generate an SVG path with right-angle bends.
    pipePath(pipe) {// sets where the pipe will extend out of the component
      const start = this.endpoint(
        pipe.source_component,
        pipe.source_port
      );

      const end = this.endpoint( //sets where the pipe will end  based on the target component/port
        pipe.target_component,
        pipe.target_port
      );

      if (!start || !end) { // if either endpoint or startpoint are missing return an empty string
        return '';
      }

      // Short straight segments extending out from each port.
      // start and end are the two port positions.
      // dx and dy describe each port's outward direction:
      // Right: (1, 0), Left: (-1, 0), Down: (0, 1), Up: (0, -1).
      // The routing below is intended for horizontal/vertical port directions.

      // Create point a, 24 diagram units outward from the starting port.
      const a = {
        x: start.x + 24 * start.dx, // Move horizontally according to start.dx.
        y: start.y + 24 * start.dy, // Move vertically according to start.dy.
      };

      // Create point b, 24 diagram units outward from the ending port.
      // The final pipe segment will travel from b back into the ending port.
      const b = {
        x: end.x + 24 * end.dx, // Move horizontally according to end.dx.
        y: end.y + 24 * end.dy, // Move vertically according to end.dy.
      };

      // This variable will hold an array of bend points.
      // "let" allows us to assign its value in one of the branches below.
      let elbows;

      if (
        // Math.abs removes the sign, so left and right are treated alike.
        // For horizontal ports, |dx| is approximately 1; for vertical ports, 0.
        Math.abs(start.dx) > 0.5 &&
        // && means BOTH conditions must be true.
        Math.abs(end.dx) > 0.5
      ) {
        // BOTH ports face horizontally.

        // Find the horizontal midpoint between a and b.
        const x = (a.x + b.x) / 2;

        // Place two bends along that shared x-coordinate.
        // The route from a to b is horizontal, then vertical, then horizontal.
        elbows = [
          { x, y: a.y }, // First bend: midpoint x, same height as a.
          { x, y: b.y }, // Second bend: midpoint x, same height as b.
          // { x, y: a.y } is shorthand for { x: x, y: a.y }.
        ];
      } else if (
        // If the horizontal case did not apply, check whether both face vertically.
        Math.abs(start.dy) > 0.5 &&
        Math.abs(end.dy) > 0.5
      ) {
        // BOTH ports face vertically.

        // Find the vertical midpoint between a and b.
        const y = (a.y + b.y) / 2;

        // Place two bends along that shared y-coordinate.
        // The route from a to b is vertical, then horizontal, then vertical.
        elbows = [
          { x: a.x, y }, // First bend: same x as a, midpoint y.
          { x: b.x, y }, // Second bend: same x as b, midpoint y.
          // { x: a.x, y } is shorthand for { x: a.x, y: y }.
        ];
      } else if (Math.abs(start.dx) > 0.5) {
        // The starting port faces horizontally and the ending port vertically.

        // One bend is enough:
        // Travel horizontally from a to this bend, then vertically to b.
        elbows = [
          { x: b.x, y: a.y }, // Same x as b and same y as a.
        ];
      } else {
        // For horizontal/vertical ports, the remaining case is:
        // starting port vertical, ending port horizontal.

        // Travel vertically from a to this bend, then horizontally to b.
        elbows = [
          { x: a.x, y: b.y }, // Same x as a and same y as b.
        ];
      }

      // Arrange all points in the order the pipe should follow.
      // ...elbows inserts each bend point into this array individually.
      return [start, a, ...elbows, b, end]
        .map(
          // Convert each point into an SVG drawing command.
          // point is the current coordinate object; index is its array position.
          (point, index) =>
            // index is 0 for the first point, which is falsy: choose 'M'.
            // Every later index is nonzero, which is truthy: choose 'L'.
            // M = move to this position without drawing.
            // L = draw a straight line from the previous position to this position.
            // ${...} inserts a value into the string.
            `${index ? 'L' : 'M'} ${point.x} ${point.y}`
        )
        // Combine the command strings into one string, separated by spaces.
        // Example result: "M 100 100 L 124 100 L 124 200 L 200 200"
        .join(' ');
          },

    // Format a sensor reading or valve command.
    reading(node) {
      // updates users if solenoid valve has an unknown value
      if (node.kind === 'solenoid_valve') {
        if (node.commanded_open == null) {
          return 'Command unknown';
        }

        return `Command: ${
          node.commanded_open ? 'OPEN' : 'CLOSED'
        }`;
      }
      // if the value is null return no reading
      if (node.value == null) {
        return 'No reading';
      }
      // if the value is a number set it to have a 1 decimal point
      const value =
        typeof node.value === 'number'
          ? node.value.toFixed(1)
          : node.value;

      return `${value}${node.units ? ' ' + node.units : ''}`;
    },

    // Position the tag below the symbol.
    labelY(node) {
      return this.halfSize(node).y + 22;
    },

    // Convert mouse/screen coordinates to SVG coordinates.
    point(event) {
      return new DOMPoint(
        event.clientX,
        event.clientY
      ).matrixTransform(
        this.$refs.svg.getScreenCTM().inverse()
      );
    },


    handleBackspace(event) {
      // if the component is not editable and not selecte we return
      if (!this.editable || this.selected === null) {
        return;
      }
      // prevents regular default backspaces
      event.preventDefault();
      // if it is selected we just call delete component
      this.deleteComponent(this.selected);

      console.log('Delete component:', this.selected);
    },
    selectPipe(pipe){
      // selects the pipe of the 
      this.selectedPipe = pipe.id;
      this.selected = null;
      console.log('Selected pipe:', pipe);
    },

    // Select a component and optionally begin dragging.
    select(event, node) {
      if (event.button !== 0) {
        return;
      }
      // sets the selected component to the node id
      this.selected = node.id;
      this.message = '';
      this.selectedPipe = null;

      this.$emit('component-selected', {
        // outputs the component-selected: id
        id: node.id,
      });
      // make the diagram’s outer element receive keyboard input
      // Give the diagram keyboard focus so it can receive keys like Escape.
      this.$refs.root.focus();
      // if it is not editable we return
      // In view mode, selection is allowed, but dragging is not.
    // Everything above still happens; everything below is skipped.
      if (!this.editable) {
        return;
      } 
      
      //search through the pipes to see if the selected pipe is found.
      if(this.selectedPipe !== null){
        const pipe = this.pipefind(p =>p.id === this.selectedPipe);
        console.log(pipe);
       
      }
      //keep track of the mouse
      const p = this.point(event);

    // Store the information needed for the upcoming drag.
        this.dragging = {
          id: node.id,         // Which component will move.
          dx: node.x - p.x,    // Horizontal offset from mouse to component center.
          dy: node.y - p.y,    // Vertical offset from mouse to component center.
          moved: false,       // The drag has started, but no movement happened yet.
        };


      this.hoverId = null; 
    // Keep sending this pointer's events to the SVG during the drag,
    // even if the pointer moves outside its boundaries.
      this.$refs.svg.setPointerCapture(
        event.pointerId
      );
    },

    // Update a component's position while dragging.
    move(event) {
      if (!this.dragging) {
        return;
      }
// Find the component whose ID was saved when dragging began.
      const node = this.nodes.find(
        n => n.id === this.dragging.id
      );

      const p = this.point(event);
 // Calculate the component's new horizontal position.
      node.x = Math.max(
        65,
        Math.min(
          930,
          Math.round(p.x + this.dragging.dx)
        )
      );
  // Calculate the component's new vertical position.
      node.y = Math.max(
        60,
        Math.min(
          560,
          Math.round(p.y + this.dragging.dy)
        )
      );

      this.dragging.moved = true;
    },

    // Finish dragging and send the new coordinates to Python.
    finish(event) {
      if (this.dragging?.moved) {
        const node = this.nodes.find(
          n => n.id === this.dragging.id
        );

        this.$emit('component-moved', {
          id: node.id,
          x: node.x,
          y: node.y,
        });
      }

      this.dragging = null;

      if (
        this.$refs.svg.hasPointerCapture(
          event.pointerId
        )
      ) {
        this.$refs.svg.releasePointerCapture(
          event.pointerId
        );
      }
    },

    // Count connections already attached to a port.
    used(component, port) {
      return this.pipes.filter(
        p =>
          (
            p.source_component === component &&
            p.source_port === port
          ) ||
          (
            p.target_component === component &&
            p.target_port === port
          )
      ).length;
    },
   

    // Clicking one port starts a connection.
    // Clicking a second port completes it.
    connect(node, port) {
      if (!this.editable) {
        return;
      }

      this.message = '';

      if (
        this.used(node.id, port.id) >=
        (port.max_connections ?? 1)
      ) {
        this.message =
          'This port has reached its connection limit.';
        return;
      }

      if (!this.pending) {
        this.pending = {
          component: node.id,
          port: port.id,
          kind: port.kind,
        };
          

        return;
      }

      const source = this.pending;
      this.pending = null;

      if (source.component === node.id) {
        this.message = 'Choose a different component.';
        return;
      }
  

      if (source.kind !== port.kind) {
        this.message =
          'The ports must have the same kind.';
        return;
      }

      const duplicate = this.pipes.some(
        p =>
          (
            p.source_component === source.component &&
            p.source_port === source.port &&
            p.target_component === node.id &&
            p.target_port === port.id
          ) ||
          (
            p.target_component === source.component &&
            p.target_port === source.port &&
            p.source_component === node.id &&
            p.source_port === port.id
          )
      );

      if (duplicate) {
        this.message =
          'These ports are already connected.';
        return;
      }

      const pipe = {
        id: `pipe-web-${Date.now()}-${++this.connectionCounter}`,
        source_component: source.component,
        source_port: source.port,
        target_component: node.id,
        target_port: port.id,
        medium: 'pressurant',
      };

      this.pipes.push(pipe);

      this.$emit(
        'connection-created',
        copy(pipe)
      );
    },

    // Position the hover tooltip inside the canvas.
    tooltip(event, node) {
      if (this.dragging) {
        return;
      }

      this.hoverId = node.id;

      const rect =
        this.$refs.root.getBoundingClientRect();

      this.tooltipX = Math.max(
        0,
        Math.min(
          event.clientX - rect.left + 16,
          rect.width - 285
        )
      );

      this.tooltipY = Math.max(
        0,
        Math.min(
          event.clientY - rect.top + 16,
          rect.height - 220
        )
      );
    },
  },

  // Vue template: draws the diagram using SVG.
  template: `
    <div
      ref="root"
      class="pid-canvas-root"
      tabindex="0"
      style="position:relative; outline:none"
      @keydown.backspace.prevent="handleBackspace"
      @keydown.esc="
        pending = null;
        message = '';
        hoverId = null
      "
    >
      <svg
        ref="svg"
        class="pid-svg"
        viewBox="0 0 1000 680"
        role="img"
        aria-label="GN2 pressurant piping diagram"
        @pointermove="move"
        @pointerup="finish"
        @pointercancel="finish"
        @pointerdown.self="
          pending = null;
          message = ''
        "
      >
        <defs>
          <pattern
            :id="'pid-grid-' + $.uid"
            width="25"
            height="25"
            patternUnits="userSpaceOnUse"
          >
            <circle
              cx="1"
              cy="1"
              r="1"
              class="pid-grid-dot"
            />
          </pattern>
        </defs>

        <!-- Background -->
        <rect
          width="1000"
          height="680"
          class="pid-background"
          @pointerdown="
            pending = null;
            message = ''
          "
        />

        <!-- Grid -->
        <rect
          width="1000"
          height="680"
          :fill="'url(#pid-grid-' + $.uid + ')'"
          pointer-events="none"
        />

        <!-- Fluid connections -->
        <g
          class="pid-pipes"
          pointer-events="none"
        >
          <path
            v-for="pipe in pipes"
            :key="pipe.id"
            :data-connection-id="pipe.id"
            :d="pipePath(pipe)"
            class="pid-pipe pid-pipe-pressurant"

            pointer-events="stroke"
            style="cursor: pointer"

            :style="{
              stroke: selectedPipe === pipe.id ? '#ff8800' : '#7441c8',
              strokeWidth: selectedPipe === pipe.id ? 5 : 3
            }"

            @pointerdown.stop=""
            @click.stop="selectPipe(pipe)"
          />
        </g>

        <!-- Components -->
        <g
          v-for="node in nodes"
          :key="node.id"
          :data-component-id="node.id"
          :transform="
            'translate(' + node.x + ',' + node.y + ')'
          "
          class="pid-node"
          :class="{
            'pid-node-selected': selected === node.id,
            'pid-node-dragging': dragging?.id === node.id
          }"
          @pointerdown.stop="select($event, node)"
          @pointerenter="tooltip($event, node)"
          @pointerleave="hoverId = null"
        >
          <title>
            {{ node.tag }} — {{ node.title }}
          </title>

          <g
            :transform="
              'rotate(' + (node.rotation || 0) + ')'
            "
            class="pid-shape"
          >
            <!-- Tank -->

            <template v-if="node.kind === 'tank'"
            >
            
              <rect
                x="-42"
                y="-64"
                width="84"
                height="128"
                rx="35"
                class="pid-symbol pid-tank"
                
              />
             

              <text
                y="7"
                text-anchor="middle"
                class="pid-tank-label"
              >
                GN₂
              </text>
             
              
           
            </template>

            <!-- Solenoid valve -->
            <template
              v-else-if="node.kind === 'solenoid_valve'"
            >
              <path
                d="M -28 -25 H 28 L -28 25 H 28 Z"
                class="pid-valve-body"
              />

              <path
                d="M 28 0 H 45"
                class="pid-symbol-line"
              />

              <rect
                x="38"
                y="-10"
                width="20"
                height="20"
                class="pid-coil"
              />

              <text
                x="48"
                y="4"
                text-anchor="middle"
                class="pid-coil-letter"
              >
                S
              </text>
            </template>

            <!-- Pressure transducer or thermocouple -->
            <template v-else>
              <circle
                r="25"
                class="pid-symbol"
                :class="{
                'pid-thermocouple': node.kind === 'thermocouple',
                'pid-pressure_transducer': node.kind === 'pressure_transducer'
                }"
              />
              
              <text
                y="8"
                text-anchor="middle"
                class="pid-symbol-letter"
                
              >
                {{ node.kind === 'thermocouple' ? 'T' : 'P' }}
              </text>
            </template>

            <!-- Connection handles -->
            <circle
              v-for="port in (editable ? node.ports : [])"
              :key="port.id"
              :data-port="port.id"
              :cx="localPort(node, port).x"
              :cy="localPort(node, port).y"
              r="6"
              class="pid-port"
              :class="{
                'pid-port-pending':
                  pending?.component === node.id &&
                  pending?.port === port.id
              }"
              @pointerdown.stop=""
              @click.stop="connect(node, port)"
            >
              <title>{{ port.id }}</title>
            </circle>
          </g>

          <!-- Component tag -->
          <text
            :y="labelY(node)"
            text-anchor="middle"
            class="pid-tag"
          >
            {{ node.tag }}
          </text>

          <!-- Reading or command state -->
          <text
            :y="labelY(node) + 18"
            text-anchor="middle"
            class="pid-reading"
          >
            {{ reading(node) }}
          </text>
        </g>
      </svg>

      <!-- Editing instructions or validation message -->
      <div class="pid-canvas-hint">
        {{
          message ||
          (
            pending
              ? 'Select a second port · Esc cancels'
              : editable
                ? 'Drag components · hover to see ports · click two ports to connect'
                : 'View mode · hover or click a component for details'
          )
        }}
      </div>

      <!-- Hover details -->
      <div
        v-if="hovered"
        class="pid-tooltip"
        :style="{
          left: tooltipX + 'px',
          top: tooltipY + 'px'
        }"
      >
        <div class="pid-tooltip-title">
          {{ hovered.tag }}
        </div>

        <div>
          {{ hovered.title }}
        </div>

        <dl>
          <dt>Reading</dt>
          <dd>{{ reading(hovered) }}</dd>

          <dt>Channel</dt>
          <dd>{{ hovered.channel || 'Unassigned' }}</dd>

          <dt>Quality</dt>
          <dd>{{ hovered.quality || 'Unknown' }}</dd>
        </dl>

        <div
          v-if="hovered.notes"
          class="pid-tooltip-note"
        >
          {{ hovered.notes }}
        </div>
      </div>
    </div>
  `,
};